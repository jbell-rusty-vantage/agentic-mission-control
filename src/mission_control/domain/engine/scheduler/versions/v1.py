"""scheduler@1. Fold observations, activate units, grant slots and decide completion."""

from dataclasses import replace
from datetime import datetime, timedelta
from typing import cast

from mission_control.domain.engine.compiler.compile_types import GraphIR
from mission_control.domain.engine.compiler.manifest_types import Group
from mission_control.domain.engine.engine_errors import NotBuilt
from mission_control.domain.engine.expressions import ExpressionEvaluator
from mission_control.domain.engine.scheduler.activation import classify, decide_routes, evaluate
from mission_control.domain.engine.scheduler.completion import (
    decide_outcome,
    is_run_closed,
    settled,
)
from mission_control.domain.engine.scheduler.decisions import Decide, Skip, Step
from mission_control.domain.engine.scheduler.failure_policy import apply_failure_policy
from mission_control.domain.engine.scheduler.projection import StepProjection
from mission_control.domain.engine.scheduler.slots import grant_slots, measure_argument
from mission_control.domain.engine.scheduler.state import (
    CancelReason,
    DecideCause,
    RunState,
    SkipReason,
    TickInputs,
    UnitStatus,
    UnitView,
)

name = "scheduler@1"
MAX_ARGUMENT_BYTES = 262_144


def _unchanged(u: UnitView, cause: DecideCause) -> Decide:
    return Decide(
        u.address,
        u.attempt,
        cause,
        u.status,
        u.held,
        u.wait_reason,
        u.wait_detail,
        u.release_result,
        cast(CancelReason | None, u.reason),
        u.reason_detail,
        (),
        {},
        None,
        None,
    )


def _change(u: UnitView, cause: DecideCause, status: UnitStatus) -> Decide:
    return Decide(
        u.address, u.attempt, cause, status, False, None, None, None, None, None, (), {}, None, None
    )


def _cancel(u: UnitView, reason: CancelReason) -> Decide:
    return replace(
        _change(u, "cancel", "cancelled"), reason=reason, settles=u.pending and not u.start_listed
    )


def _fold(ir: GraphIR, s: RunState, inp: TickInputs, p: StepProjection) -> bool:
    hit = False
    for result in sorted(s.settlements, key=lambda item: (item.address, item.attempt)):
        u = p.units[result.address]
        if result.attempt != u.attempt or settled(u):
            dec = replace(
                _unchanged(u, "settlement"),
                attempt=result.attempt,
                settlement_hash=result.result_hash,
            )
        else:
            dec, fails = apply_failure_policy(ir.stages[u.stage], u, result, ir.fail_fast)
            hit |= fails
        p.append(dec)
    for observation in sorted(s.conditions, key=lambda item: (item.address, item.attempt)):
        u = p.units[observation.address]
        dec = _unchanged(u, "condition")
        if (
            observation.attempt == u.attempt
            and u.status in ("running", "paused", "waiting")
            and u.pending
        ):
            if observation.condition == "waiting":
                dec = replace(
                    _change(u, "condition", "waiting"),
                    wait_reason="person",
                    wait_detail=observation.wait_id,
                )
            elif observation.condition == "paused":
                dec = replace(
                    _change(u, "condition", "paused"),
                    wait_reason="paused",
                    wait_detail=observation.wait_id,
                )
            else:
                dec = _change(u, "condition", "running")
        p.append(replace(dec, attempt=observation.attempt, condition_index=observation.index))
    silent_before = inp.now - timedelta(seconds=inp.sealed.silence_bound_s)
    for address in sorted(p.units):
        u = p.units[address]
        if hit:
            if not settled(u):
                p.append(_cancel(u, "fail_fast"))
        elif (
            u.status == "cancelled"
            and u.pending
            and u.start_listed
            and u.last_mark_at is not None
            and u.last_mark_at < silent_before
        ):
            p.append(replace(_unchanged(u, "cancel"), settles=True))
    return hit


def _activate(ir: GraphIR, p: StepProjection, evaluator: ExpressionEvaluator) -> None:
    addresses = sorted(p.units)
    while True:
        before = len(p.decisions)
        routed = {source for source, _, _ in p.outcomes}
        for address in addresses:
            u = p.units[address]
            if (
                u.status in ("accepted", "rejected", "failed")
                and not u.held
                and address not in routed
            ):
                route = decide_routes(ir.stages[u.stage], u, p.facts(), evaluator)
                if route is not None:
                    p.append(route)
        for address in addresses:
            u = p.units[address]
            if u.status != "blocked":
                continue
            stage = ir.stages[u.stage]
            incoming = classify(stage, ir, p.units, p.outcomes)
            active = evaluate(
                stage.join, incoming, p.facts(), stage.when, stage.bindings, p.heads, evaluator
            )
            if active.result == "release":
                p.append(replace(_change(u, "release", "ready"), release_result="release"))
                for surplus in active.surplus:
                    sibling = p.units[surplus]
                    if not settled(sibling):
                        p.append(_cancel(sibling, "surplus"))
            elif active.result == "skip":
                p.append(Skip(address, cast(SkipReason, active.reason)))
            elif active.result == "closed":
                p.append(
                    replace(
                        _change(u, "closed", "cancelled"),
                        release_result="closed",
                        reason="upstream_not_accepted",
                        reason_detail=active.detail,
                        settles=u.pending and not u.start_listed,
                    )
                )
            elif (u.wait_reason, u.wait_detail, u.release_result) != (
                "upstream",
                active.detail,
                "wait",
            ):
                p.append(
                    replace(
                        _change(u, "wait", "blocked"),
                        release_result="wait",
                        wait_reason="upstream",
                        wait_detail=active.detail,
                    )
                )
        if len(p.decisions) == before:
            return


def _wake(p: StepProjection, inp: TickInputs) -> datetime | None:
    if any(u.wait_reason == "worker_capacity" for u in p.units.values()):
        return inp.now + timedelta(seconds=30)
    return None


def step(ir: GraphIR, s: RunState, inp: TickInputs, evaluator: ExpressionEvaluator) -> Step:
    for stage in ir.stages.values():
        if stage.kind != "agent":
            raise NotBuilt(f"kind:{stage.kind}")
        if isinstance(stage.join, Group):
            raise NotBuilt("join:group")
    if s.commands or s.timers:
        raise NotBuilt("commands" if s.commands else "timers")
    p = StepProjection(s)
    hit = _fold(ir, s, inp, p)
    # Part 2 has no containers in scheduler@1.
    more = False
    if not hit:
        _activate(ir, p, evaluator)
        if s.run_status == "active":
            ready = [u for u in p.units.values() if u.status == "ready" and not u.pending]
            wake = _wake(p, inp)
            size = measure_argument(p.decisions, wake, True, inp.sealed)
            grants, more = grant_slots(
                ready,
                p.view,
                ir,
                inp,
                size,
                max_argument_bytes=MAX_ARGUMENT_BYTES,
                has_decisions=bool(p.decisions),
            )
            for grant in grants:
                p.append(grant)
    end = None
    if hit or is_run_closed(p.view):
        complete = decide_outcome(p.view, hit)
        end = complete.result
        p.append(complete)
        # Mandatory results and Complete share one tick, even when they exceed the admission bound.
        more = False
    return Step(tuple(p.decisions), _wake(p, inp), end, more, p.view)
