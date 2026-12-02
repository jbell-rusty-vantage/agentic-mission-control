"""Rebuild the decided columns from ordered journal records (05 A8)."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Literal, cast

from mission_control.domain.engine.canonical_json import Hash, decode_value
from mission_control.domain.engine.compiler.compile_types import Address
from mission_control.domain.engine.scheduler.decisions import (
    Admit,
    Complete,
    Decide,
    Decision,
    NewUnit,
    Route,
    Skip,
)
from mission_control.domain.engine.scheduler.state import (
    EdgeOutcome,
    FactValue,
    ReleaseResult,
    RouteForm,
    RunResult,
    UnitStatus,
    WaitReason,
)
from mission_control.domain.surface.edge_types import JsonValue


@dataclass(frozen=True)
class JournalRow:
    position: int
    kind: Literal["decision", "event"]
    scope: Address
    body: Mapping[str, JsonValue]


@dataclass(frozen=True)
class UnitProjection:
    address: Address
    stage: Address
    kind: str
    parent: Address
    status: UnitStatus
    held: bool
    attempt: int
    wait_reason: WaitReason | None
    wait_detail: str | None
    release_result: ReleaseResult | None
    reason: str | None
    reason_detail: Address | None


@dataclass(frozen=True)
class RunProjection:
    units: Mapping[Address, UnitProjection]
    edge_outcomes: Mapping[tuple[Address, Address, RouteForm], EdgeOutcome]
    facts: Mapping[tuple[Address, str], FactValue]
    accepted_heads: Mapping[tuple[Address, str], Hash]
    result: RunResult | None
    accepted: bool | None


def _items(row: JournalRow, key: str) -> list[JsonValue]:
    value = row.body[key]
    if not isinstance(value, list):
        raise ValueError(f"decision row {row.position}: {key} must be an array")
    return value


def reduce(rows: Sequence[JournalRow]) -> RunProjection:
    units: dict[Address, UnitProjection] = {}
    edges = {}
    facts = {}
    heads = {}
    result = None
    accepted = None
    for row in sorted(rows, key=lambda item: item.position):
        if row.kind == "event":
            continue
        for entry in _items(row, "created"):
            created = cast(NewUnit, decode_value(NewUnit, entry))
            if created.address in units:
                raise ValueError(f"unit already created: {created.address}")
            units[created.address] = UnitProjection(
                created.address,
                created.stage,
                created.kind,
                created.parent,
                "blocked",
                False,
                0,
                "upstream",
                None,
                None,
                None,
                None,
            )
        for entry in _items(row, "decisions"):
            decision = cast(Decision, decode_value(Decision, entry))
            match decision:
                case Decide():
                    unit = units[decision.address]
                    units[unit.address] = replace(
                        unit,
                        status=decision.status,
                        held=decision.held,
                        wait_reason=decision.wait_reason,
                        wait_detail=decision.wait_detail,
                        release_result=decision.release_result or unit.release_result,
                        reason=decision.reason,
                        reason_detail=decision.reason_detail,
                    )
                    if decision.cause == "settlement" and decision.status == "accepted":
                        for output in decision.accepted:
                            heads[unit.address, output.name] = output.hash
                        prefix = unit.stage.rsplit("/", 1)[-1] + "."
                        for fact, value in decision.facts.items():
                            facts[unit.address, fact.removeprefix(prefix)] = value
                case Skip():
                    unit = units[decision.address]
                    units[unit.address] = replace(
                        unit,
                        status="skipped",
                        release_result="skip",
                        reason=decision.reason,
                        wait_reason=None,
                        wait_detail=None,
                    )
                case Admit():
                    unit = units[decision.address]
                    units[unit.address] = replace(
                        unit,
                        status="running",
                        attempt=decision.attempt,
                        wait_reason=None,
                        wait_detail=None,
                    )
                case Route():
                    if decision.upstream not in units:
                        raise KeyError(decision.upstream)
                    for outcome in decision.outcomes:
                        if outcome.consumer not in units:
                            raise KeyError(outcome.consumer)
                        edges[decision.upstream, outcome.consumer, outcome.form] = outcome.outcome
                case Complete():
                    result, accepted = decision.result, decision.accepted
    return RunProjection(units, edges, facts, heads, result, accepted)
