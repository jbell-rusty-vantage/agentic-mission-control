"""Drive a scheduler step from a consistent snapshot and commit its work list."""

import json
from collections.abc import Callable
from datetime import datetime, timedelta
from functools import lru_cache
from time import monotonic_ns
from typing import cast

from mission_control.application.launch.launch_rows import LaunchScope
from mission_control.application.ports.run_ledger_port import (
    AppliedWork,
    LedgerRefusal,
    RunLedgerPort,
    TickRecord,
)
from mission_control.domain.engine.canonical_json import Hash, decode_value, hash_bytes
from mission_control.domain.engine.compiler.compile_types import GraphIR
from mission_control.domain.engine.engine_errors import PlanError, SchedulerVersionUnserved
from mission_control.domain.engine.scheduler.activation import classify
from mission_control.domain.engine.scheduler.decisions import Admit, DecidedView, Step
from mission_control.domain.engine.scheduler.scheduler import Scheduler, list_served_versions
from mission_control.domain.engine.scheduler.state import TickInputs
from mission_control.domain.engine.sealed_plan import seal_plan
from mission_control.domain.engine.temporal_names import (
    derive_run_workflow_id,
    derive_scope_workflow_id,
)
from mission_control.domain.engine.unit_wire import (
    RunInput,
    TickInput,
    UnitRef,
    UnitStart,
    WorkList,
)
from mission_control.domain.surface.edge_types import TenantId


class RunUnknown(Exception):
    pass


class RunNotActive(Exception):
    pass


@lru_cache(maxsize=128)
def _graph(digest: Hash, text: str) -> GraphIR:
    if hash_bytes(text.encode()) != digest:
        raise PlanError("sealed graph hash mismatch")
    return cast(GraphIR, decode_value(GraphIR, {**json.loads(text), "hash": digest}))


def _work_list(run: RunInput, scope_id: str, work: AppliedWork) -> WorkList:
    def unit(address: str, attempt: int) -> UnitRef:
        return UnitRef(run.tenant, run.application, run.run_id, address, attempt)

    starts = tuple(
        UnitStart(unit(a, n), kind, plan, config, scope_id, turns)
        for a, n, kind, plan, config, turns in work.start
    )
    return WorkList(
        starts,
        tuple(unit(a, n) for a, n in work.cancel),
        (),
        (),
        work.next_wake,
        work.ended,
        work.more,
    )


class Tick:
    def __init__(
        self,
        ledger: RunLedgerPort,
        scheduler: Scheduler,
        installation: str,
        clock: Callable[[], datetime],
    ) -> None:
        self.ledger = ledger
        self.scheduler = scheduler
        self.installation = installation
        self.clock = clock

    async def run(self, inp: TickInput) -> WorkList:
        run = inp.run
        scope = LaunchScope(TenantId(run.tenant), run.application)
        workflow_id = derive_run_workflow_id(self.installation, run.application, run.run_id)
        scope_id = derive_scope_workflow_id(workflow_id, run.prefix)
        stored = await self.ledger.tick_reply(scope, inp.tick_id)
        if stored is not None:
            return _work_list(run, scope_id, stored)
        now = self.clock()
        await self.ledger.clear_hint(scope, run.run_id, run.prefix)
        capacity = await self.ledger.read_capacity()
        values = await self.ledger.sealed_values(scope, run.run_id)
        if values is None:
            raise RunUnknown
        sealed, graph_text, inputs = values
        if sealed.scheduler not in list_served_versions():
            raise SchedulerVersionUnserved(sealed.scheduler)
        graph = _graph(sealed.graph_hash, graph_text)
        for moved in range(3):
            before_load = monotonic_ns()
            state = await self.ledger.load_state(scope, run.run_id, run.prefix)
            after_load = monotonic_ns()
            if state is None:
                raise RunUnknown
            if state.run_status == "pending":
                raise RunNotActive
            woke = tuple("reconcile" if w == "timer" and not state.timers else w for w in inp.woke)
            if state.run_status == "ended":
                view = DecidedView(state.units, state.edge_outcomes, state.accepted_heads)
                step = Step((), None, state.run_result, False, view)
            else:
                step = self.scheduler.step(graph, state, TickInputs(now, woke, capacity, sealed))
            plans = []
            for decision in step.decisions:
                if isinstance(decision, Admit):
                    stage = graph.stages[decision.address]
                    incoming = classify(stage, graph, step.view.units, step.view.edge_outcomes)
                    plans.append(
                        seal_plan(stage, decision, incoming, step.view.accepted_heads, inputs)
                    )
            wake = now + timedelta(seconds=sealed.reconcile_interval_s)
            record = TickRecord(
                woke,
                now,
                (after_load - before_load) // 1_000_000,
                (monotonic_ns() - after_load) // 1_000_000,
                len(state.units),
                moved,
                min(wake, step.next_wake) if step.next_wake else wake,
            )
            try:
                applied = await self.ledger.apply_decisions(
                    scope,
                    run.run_id,
                    run.prefix,
                    inp.tick_id,
                    state.position,
                    step,
                    plans,
                    record,
                    sealed,
                )
            except LedgerRefusal as error:
                if error.code != "HEAD_MOVED":
                    raise
            else:
                return _work_list(run, scope_id, applied)
        return WorkList((), (), (), (), now, None, True)
