"""Release fenced map results, drain before close and wake idle capacity waiters."""

from dataclasses import replace
from datetime import timedelta

from mission_control.domain.engine.compiler.compile_types import GraphIR
from mission_control.domain.engine.expressions import ExpressionEvaluator
from mission_control.domain.engine.scheduler.decisions import Step
from mission_control.domain.engine.scheduler.state import RunState, TickInputs
from mission_control.domain.engine.scheduler.versions.v3 import instance_step

name = "scheduler@4"


def step(graph: GraphIR, state: RunState, inp: TickInputs, evaluator: ExpressionEvaluator) -> Step:
    result = instance_step(graph, state, inp, evaluator, fenced_cancellations=True)
    # Settlements signal the owning scope. An idle competitor gets no signal when
    # some other run releases its permits. Keep the ordinary wake while we have
    # local drives, and never postpone an earlier timer or poll a suspended run.
    if result.next_wake and result.end is None and state.run_status == "active":
        owned = [u for u in result.view.units.values() if u.scope == state.prefix]
        if any(u.wait_reason == "worker_capacity" for u in owned) and not any(
            u.holds_slot for u in owned
        ):
            return replace(result, next_wake=min(result.next_wake, inp.now + timedelta(seconds=3)))
    return result
