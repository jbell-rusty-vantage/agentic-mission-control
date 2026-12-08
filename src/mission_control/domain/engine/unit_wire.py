"""Values exchanged by the run workflow, unit workflows and activities."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from mission_control.domain.engine.canonical_json import Hash as Hash
from mission_control.domain.engine.scheduler.state import (
    HintKind,
    RunResult,
    RunStatus,
    UnitStatus,
    WokeBy,
)
from mission_control.domain.engine.scheduler.state import (
    SettlementClass as SettlementClass,
)
from mission_control.domain.surface.edge_types import JsonValue

WOKE_BY_HINT = frozenset({"unit_settled", "command_accepted", "lease_released", "operator_done"})


@dataclass(frozen=True)
class UnitRef:
    tenant: UUID
    application: str
    run_id: UUID
    address: str
    attempt: int


@dataclass(frozen=True)
class RunInput:
    run_id: UUID
    tenant: UUID
    application: str
    prefix: str


@dataclass(frozen=True)
class UnitStart:
    unit: UnitRef
    kind: str
    plan_hash: str
    configuration_hash: str
    scope_workflow_id: str
    repair_turns: int


@dataclass(frozen=True)
class Hint:
    kind: HintKind
    address: str = ""
    attempt: int = 0


@dataclass(frozen=True)
class TickInput:
    run: RunInput
    tick_id: UUID
    woke: tuple[WokeBy, ...]


@dataclass(frozen=True)
class WorkList:
    start: tuple[UnitStart, ...]
    cancel: tuple[UnitRef, ...]
    operators: tuple[str, ...]
    resolve: tuple[str, ...]
    next_wake: datetime | None
    ended: RunResult | None
    more: bool
    scopes: tuple[RunInput, ...] = ()


@dataclass(frozen=True)
class RunResultRef:
    run_id: UUID
    result: RunResult


@dataclass(frozen=True)
class SettleInput:
    unit: UnitRef
    settlement: SettlementClass


@dataclass(frozen=True)
class Settled:
    first: bool


@dataclass(frozen=True)
class ClaimHintInput:
    unit: UnitRef
    scope_workflow_id: str


@dataclass(frozen=True)
class HintClaim:
    needed: bool


UnitSettled = Hint


@dataclass(frozen=True)
class UnitGate:
    found: bool
    run_status: RunStatus | None
    unit_status: UnitStatus | None
    current: bool | None
    settled: bool | None
    workspace_held: bool | None = False
    budget_exhausted: bool | None = False
    budget_snapshot: str | None = None


@dataclass(frozen=True)
class SealedPlanRow:
    plan: Mapping[str, JsonValue]
    plan_hash: Hash
    configuration_hash: Hash
    repair_turns: int
