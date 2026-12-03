"""Compose the stage instruction and provider defaults from a sealed plan."""

from dataclasses import dataclass

from mission_control.domain.agents.configuration_stand_in import StandInConfiguration
from mission_control.domain.engine.canonical_json import Hash
from mission_control.domain.engine.unit_wire import SealedPlanRow


@dataclass(frozen=True)
class Composition:
    standing: str
    tools: tuple[str, ...]
    window_trigger: int | None
    offload_size: int | None
    hash: Hash


def compose_step_two(config: StandInConfiguration, plan: SealedPlanRow) -> Composition:
    return Composition(config.instruction, (), None, 20_000, plan.plan_hash)
