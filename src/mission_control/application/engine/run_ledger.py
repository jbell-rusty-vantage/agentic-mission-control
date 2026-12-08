"""Decode the run ledger's snapshot and build its decision arguments (05 §5.10)."""

from collections.abc import Mapping
from typing import Any
from uuid import UUID

from pydantic import TypeAdapter

from mission_control.domain.engine.compiler.compile_types import Address
from mission_control.domain.engine.expressions import FactName
from mission_control.domain.engine.scheduler.state import (
    AcceptedHeadView,
    ConditionView,
    RunId,
    RunState,
    SettlementView,
    UnitView,
)


def loaded_state(run_id: UUID, prefix: str, row: Mapping[str, Any]) -> RunState | None:
    if row["run"] is None:
        return None
    units = TypeAdapter(tuple[UnitView, ...]).validate_python(row["units"])
    heads = TypeAdapter(tuple[AcceptedHeadView, ...]).validate_python(row["accepted_heads"])
    settlements = TypeAdapter(tuple[SettlementView, ...]).validate_python(
        [{**item, "outputs": item["saved_result"]["outputs"]} for item in row["settlements"]]
    )
    scoped_facts: dict[Address, dict[str, Any]] = {}
    for fact in row["facts"]:
        scoped_facts.setdefault(Address(fact["address"]), {})[fact["name"]] = fact["value"]
    return RunState(
        RunId(run_id),
        Address(prefix),
        row["run"]["status"],
        row["run"]["result"],
        row["head"],
        {u.address: u for u in units},
        {
            FactName(f"{f['address'].rsplit('/', 1)[-1]}.{f['name']}"): f["value"]
            for f in row["facts"]
        },
        {(e["upstream"], e["consumer"], e["form"]): e["outcome"] for e in row["edge_outcomes"]},
        {(h.address, h.output): h for h in heads},
        settlements,
        TypeAdapter(tuple[ConditionView, ...]).validate_python(row["conditions"]),
        tuple(row["commands"]),
        tuple(row["timers"]),
        scoped_facts,
        row.get("allocated_slots"),
    )
