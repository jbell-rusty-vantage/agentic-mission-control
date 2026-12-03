"""Conformance checks shared by the real-stack acceptance walk and isolated package tests."""

import tomllib
from importlib.metadata import version
from pathlib import Path

from mission_control.application.ports.provider_port import (
    Composition,
    DriveContext,
    DriveResult,
    ProviderPort,
    SessionSpec,
)
from mission_control.domain.agents.configuration_stand_in import StandInConfiguration
from mission_control.domain.engine.sealed_plan import SealedPlan
from mission_control.domain.engine.unit_wire import UnitRef


def verify_pins(adapter_directory: Path) -> None:
    for distribution, expected in tomllib.loads((adapter_directory / "pins.toml").read_text())[
        "pins"
    ].items():
        actual = version(distribution)
        if actual != expected:
            raise AssertionError(f"{distribution}: expected {expected}, installed {actual}")


async def verify_scripted_submission(
    adapter: ProviderPort,
    config: StandInConfiguration,
    composition: Composition,
    unit: UnitRef,
    plan: SealedPlan,
    ctx: DriveContext,
    *,
    session: int = 1,
) -> tuple[SessionSpec, DriveResult]:
    spec = await adapter.materialize(config, composition, None, unit, session)
    delivery = await adapter.deliver(spec, plan)
    ctx.delivery = delivery.document
    result = await adapter.drive(spec.ref, spec, ctx)
    if result.kind != "ended" or result.end != "complete" or ctx.outputs.owed():
        raise AssertionError(
            f"scripted submission failed: {result.kind}, {result.end}, {ctx.outputs.owed()}"
        )
    return spec, result
