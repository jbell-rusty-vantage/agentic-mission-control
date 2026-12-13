"""Define request and reply types for run projections, stops and container limits."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

from mission_control.domain.engine.scheduler.state import (
    ReleaseResult,
    RunResult,
    RunStatus,
    SettlementClass,
    UnitStatus,
    WaitReason,
)
from mission_control.domain.surface.edge_types import (
    JsonValue,
)
from mission_control.domain.surface.operation_spec import Page


@dataclass(frozen=True)
class ShowRunRequest:
    run_id: UUID


@dataclass(frozen=True)
class StopRunReply:
    run_id: UUID
    position: int
    scopes: tuple[str, ...]


@dataclass(frozen=True)
class ProbeEffectRequest:
    run_id: UUID
    address: str
    position: int
    attempt: int


@dataclass(frozen=True)
class ProbeEffectReply:
    run_id: UUID
    address: str
    attempt: int
    probe_attempt: int
    original_attempt: int
    key: UUID
    input_hash: str
    position: int


@dataclass(frozen=True)
class RetryAgentRequest:
    run_id: UUID
    address: str
    position: int
    attempt: int


@dataclass(frozen=True)
class RetryAgentReply:
    run_id: UUID
    address: str
    attempt: int
    next_attempt: int
    prior_plan_hash: str
    configuration_hash: str
    position: int


@dataclass(frozen=True)
class ExtendLimitRequest:
    run_id: UUID
    address: str
    position: int
    limit: int


@dataclass(frozen=True)
class LimitReply:
    state: Literal["accepted", "stale_or_ineligible"]
    receipt: Mapping[str, JsonValue] | None


@dataclass(frozen=True)
class PublicationStatus:
    export: str
    target: str
    state: str
    revision_id: UUID
    hash: str
    terminal_position: int
    changed: bool
    key: UUID | None


@dataclass(frozen=True)
class ShowRunReply:
    run_id: UUID
    workflow_id: UUID
    status: RunStatus
    result: RunResult | None
    accepted: bool | None
    created_at: datetime
    started_at: datetime | None
    ended_at: datetime | None
    position: int
    units: Mapping[str, int]
    waiting: Mapping[str, int]
    last_tick_at: datetime | None
    ticks: int
    publications: tuple[PublicationStatus, ...] = ()


PageSize = Literal[25, 100, 500]


@dataclass(frozen=True)
class ListUnitsRequest:
    run_id: UUID
    status: UnitStatus | None = None
    after: str | None = None
    limit: PageSize = 100


@dataclass(frozen=True)
class UnitLine:
    address: str
    kind: str
    status: UnitStatus
    held: bool
    attempt: int
    wait_reason: WaitReason | None
    wait_detail: str | None
    release_result: ReleaseResult | None
    reason: str | None
    reason_detail: str | None
    settlement: SettlementClass | None
    ready_at: datetime | None
    admitted_at: datetime | None
    start_requested_at: datetime | None
    session_started_at: datetime | None
    first_model_call_at: datetime | None
    settled_at: datetime | None
    decided_at: datetime | None
    definition_address: str | None = None
    parent_address: str | None = None
    owner_scope: str | None = None
    product_hash: str | None = None


@dataclass(frozen=True)
class ListUnitsReply:
    run_id: UUID
    units: tuple[UnitLine, ...]
    page: Page
