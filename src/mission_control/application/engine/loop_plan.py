"""Seal the loop position, feedback and authorized prior sessions of a direct body agent."""

from dataclasses import replace
from typing import Any, cast
from uuid import uuid5

from mission_control.application.launch.launch_rows import LaunchScope
from mission_control.application.ports.run_ledger_port import RunLedgerPort
from mission_control.domain.engine.canonical_json import decode_value
from mission_control.domain.engine.compiler.compile_types import Address, GraphIR, GraphStage
from mission_control.domain.engine.engine_errors import PlanError
from mission_control.domain.engine.scheduler.state import RunState
from mission_control.domain.engine.sealed_plan import LoopRound, SealedPlan, WorkspaceSource
from mission_control.domain.engine.unit_wire import UnitRef


async def body_plan(
    ledger: RunLedgerPort,
    scope: LaunchScope,
    unit: UnitRef,
    plan: SealedPlan,
    stage: GraphStage,
    stages: GraphIR,
    state: RunState,
) -> SealedPlan:
    prefix, marker, part = stage.address.rpartition("/iter:")
    number, _, name = part.partition("/")
    if not marker or not number.isdecimal() or "/" in name:
        return plan
    holder = stages.stages.get(Address(prefix))
    if holder is None or holder.kind != "loop":
        return plan
    summary = cast(dict[str, Any], state.units[Address(prefix)].expansion)
    iteration = int(number)
    judge = stage.kind_fields.get("role") == "judge"
    mode = "fresh" if judge else str(holder.kind_fields.get("session", "continue"))
    logical_id = str(
        uuid5(
            unit.run_id,
            (prefix if mode == "continue" else str(stage.address)) + "/" + name + "/logical",
        )
    )
    origins: tuple[WorkspaceSource, ...] = ()
    prior = {}
    if iteration > 1 and not judge:
        observed = summary["history"][iteration - 2]
        prior = {key: observed.get(key) for key in ("iteration", "facts", "carry", "feedback")}
        if mode == "continue":
            source = Address(f"{prefix}/iter:{iteration - 1}/{name}")
            previous = state.units[source]
            if previous.status != "accepted" or previous.stage != state.units[stage.address].stage:
                raise PlanError("loop continuation requires the accepted previous body attempt")
            snapshot = await ledger.workspace_snapshot(scope, unit.run_id, source, previous.attempt)
            if snapshot is None:
                raise PlanError("previous loop session has no collected workspace")
            row = await ledger.unit_plan(replace(unit, address=source, attempt=previous.attempt))
            old = cast(SealedPlan, decode_value(SealedPlan, {**row.plan, "hash": row.plan_hash}))
            if old.loop_round is None or old.loop_round.logical_session != logical_id:
                raise PlanError("loop continuation source belongs to another logical session")
            origins = (*old.loop_round.origins, snapshot)
    return replace(
        plan,
        loop_round=LoopRound(
            iteration, summary["max_iterations"], mode, logical_id, prior, origins
        ),
        collect_workspace=plan.collect_workspace or mode == "continue",
        workspace_source=origins[-1] if origins else plan.workspace_source,
    )
