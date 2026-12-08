"""scheduler@1. Fold observations, activate units, grant slots and decide completion."""

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta
from typing import cast

from mission_control.domain.engine.compiler.compile_types import Address, GraphIR
from mission_control.domain.engine.compiler.manifest_types import Group
from mission_control.domain.engine.engine_errors import NotBuilt
from mission_control.domain.engine.expressions import ExpressionEvaluator, Facts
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


def _activate(
    ir: GraphIR,
    p: StepProjection,
    evaluator: ExpressionEvaluator,
    scoped_joins: bool,
    available_inputs: frozenset[str] | None,
    facts_for: Callable[[Address], Facts] | None = None,
    owned: frozenset[Address] | None = None,
) -> None:
    addresses = sorted(p.units if owned is None else owned)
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
                route = decide_routes(
                    ir.stages[u.stage], u, facts_for(address) if facts_for else p.facts(), evaluator
                )
                if route is not None:
                    p.append(route)
        for address in addresses:
            u = p.units[address]
            if u.status != "blocked":
                continue
            stage = ir.stages[u.stage]
            incoming = classify(stage, ir, p.units, p.outcomes)
            coverage = (
                {edge.upstream: ir.stages[p.units[edge.upstream].stage].serves for edge in incoming}
                if scoped_joins
                else None
            )
            active = evaluate(
                stage.join,
                incoming,
                facts_for(address) if facts_for else p.facts(),
                stage.when,
                stage.bindings,
                p.heads,
                evaluator,
                coverage=coverage,
                available_inputs=available_inputs,
            )
            if active.result == "release":
                witness = (
                    {
                        "predecessors": [
                            {
                                "address": edge.upstream,
                                "class": edge.klass,
                                "status": edge.status,
                                "serves": coverage[edge.upstream],
                            }
                            for edge in incoming
                        ],
                        "retired": active.surplus,
                    }
                    if coverage is not None
                    else None
                )
                p.append(
                    replace(
                        _change(u, "release", "ready"), release_result="release", witness=witness
                    )
                )
                for surplus in active.surplus:
                    sibling = p.units[surplus]
                    if not settled(sibling) and not (
                        scoped_joins and _needed(ir, p, surplus, address)
                    ):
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


def _needed(ir: GraphIR, p: StepProjection, producer: Address, consumer: Address) -> bool:
    if any(export.required and export.source == producer for export in ir.exports):
        return True
    for address, unit in p.units.items():
        if address != consumer and unit.status == "blocked":
            stage = ir.stages[unit.stage]
            if any(edge.source == producer for edge in stage.incoming):
                return True
    return False


def step(ir: GraphIR, s: RunState, inp: TickInputs, evaluator: ExpressionEvaluator) -> Step:
    return step_at_version(ir, s, inp, evaluator, scoped_joins=False)


def step_at_version(
    ir: GraphIR, s: RunState, inp: TickInputs, evaluator: ExpressionEvaluator, *, scoped_joins: bool
) -> Step:
    for stage in ir.stages.values():
        if stage.kind != "agent":
            raise NotBuilt(f"kind:{stage.kind}")
        if isinstance(stage.join, Group) and not scoped_joins:
            raise NotBuilt("join:group")
    if s.commands or s.timers:
        raise NotBuilt("commands" if s.commands else "timers")
    p = StepProjection(s)
    hit = _fold(ir, s, inp, p)
    # Part 2 has no containers in scheduler@1.
    more = False
    if not hit:
        _activate(ir, p, evaluator, scoped_joins, inp.available_inputs if scoped_joins else None)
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
        if scoped_joins and any(
            row.required and (row.source, row.output) not in p.heads for row in ir.exports
        ):
            complete = replace(complete, accepted=False)
        end = complete.result
        p.append(complete)
        # Mandatory results and Complete share one tick, even when they exceed the admission bound.
        more = False
    return Step(tuple(p.decisions), _wake(p, inp), end, more, p.view)
