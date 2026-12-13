"""Dispatch a pure step to the version sealed at launch."""

from typing import Protocol

from mission_control.domain.engine.compiler.compile_types import GraphIR
from mission_control.domain.engine.engine_errors import SchedulerVersionUnserved
from mission_control.domain.engine.expressions import ExpressionEvaluator

from .decisions import Step
from .state import RunState, TickInputs
from .versions import v1, v2, v3, v4


class SchedulerVersion(Protocol):
    name: str

    def step(
        self, ir: GraphIR, s: RunState, inp: TickInputs, evaluator: ExpressionEvaluator
    ) -> Step: ...


CURRENT_SCHEDULER = v4.name
_VERSIONS: dict[str, SchedulerVersion] = {v1.name: v1, v2.name: v2, v3.name: v3, v4.name: v4}


def list_served_versions() -> tuple[str, ...]:
    return tuple(_VERSIONS)


class Scheduler:
    def __init__(self, evaluator: ExpressionEvaluator) -> None:
        self.evaluator = evaluator

    def step(self, ir: GraphIR, s: RunState, inp: TickInputs) -> Step:
        version = _VERSIONS.get(inp.sealed.scheduler)
        if version is None:
            raise SchedulerVersionUnserved(inp.sealed.scheduler)
        return version.step(ir, s, inp, self.evaluator)
