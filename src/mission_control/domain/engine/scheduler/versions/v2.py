"""Apply scoped joins and required workflow exports to newly sealed runs."""

from mission_control.domain.engine.compiler.compile_types import GraphIR
from mission_control.domain.engine.expressions import ExpressionEvaluator
from mission_control.domain.engine.scheduler.decisions import Step
from mission_control.domain.engine.scheduler.state import RunState, TickInputs
from mission_control.domain.engine.scheduler.versions.v1 import step_at_version

name = "scheduler@2"


def step(ir: GraphIR, s: RunState, inp: TickInputs, evaluator: ExpressionEvaluator) -> Step:
    return step_at_version(ir, s, inp, evaluator, scoped_joins=True)
