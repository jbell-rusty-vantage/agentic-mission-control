"""Decide a settled attempt from its saved outputs and the stage's declarations (05 A4)."""

from mission_control.domain.engine.compiler.compile_types import GraphStage
from mission_control.domain.engine.expressions import FactName

from .decisions import Decide
from .state import FactValue, SettlementView, UnitStatus, UnitView


def holds_required_outputs(stage: GraphStage, settlement: SettlementView) -> bool:
    names = {output.name for output in settlement.outputs}
    return all(
        not output.required or output.standard or output.name in names for output in stage.outputs
    )


def apply_failure_policy(
    stage: GraphStage, unit: UnitView, settlement: SettlementView, fail_fast: bool
) -> tuple[Decide, bool]:
    kind = settlement.settlement
    if kind == "complete" and not holds_required_outputs(stage, settlement):
        kind = "incomplete"

    status: UnitStatus
    held = False
    detail = None
    if kind == "complete":
        status = "accepted"
    elif kind in ("incomplete", "cut_short", "declined"):
        status = "rejected"
        held = stage.on_reject is None
        detail = "rejected" if held else None
    elif kind == "uncertain":
        status, detail = "waiting", "uncertain"
    elif kind == "stopped":
        status = "cancelled"
    elif stage.on_fail is None:
        status, detail = "waiting", "fault"
    else:
        status = "failed"

    declared = {entry.name: {f.name for f in entry.facts} for entry in stage.outputs}
    accepted = tuple(o for o in settlement.outputs if o.name in declared and status == "accepted")
    key = stage.address.rsplit("/", 1)[-1]
    facts: dict[FactName, FactValue] = {
        FactName(f"{key}.{name}"): value
        for output in accepted
        for name, value in output.facts.items()
        if name in declared[output.name]
    }
    decision = Decide(
        unit.address,
        settlement.attempt,
        "settlement",
        status,
        held,
        "person" if detail else None,
        detail,
        None,
        "stop" if kind == "stopped" else None,
        None,
        accepted,
        facts,
        settlement.result_hash,
        None,
    )
    return decision, fail_fast and status in {"rejected", "failed"} and not held
