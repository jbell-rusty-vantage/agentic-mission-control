"""Read tenant-scoped run and unit projections through the Run ledger."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from mission_control.application.authoring.operation_refusal import operation_refusal
from mission_control.application.launch.launch_rows import LaunchScope, scope_of
from mission_control.domain.engine.compiler.findings import Refusal
from mission_control.domain.engine.compiler.registry.compiler_registries import CompilerRegistries
from mission_control.domain.engine.scheduler.state import (
    ReleaseResult,
    RunResult,
    RunStatus,
    SettlementClass,
    UnitStatus,
    WaitReason,
)
from mission_control.domain.surface.edge_types import CallContext, Handler, OperationEntry


@dataclass(frozen=True)
class ShowRunRequest:
    run_id: UUID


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


@dataclass(frozen=True)
class ListUnitsReply:
    run_id: UUID
    units: tuple[UnitLine, ...]
    next: str | None


class RunReads(Protocol):
    async def show_run(self, scope: LaunchScope, run_id: UUID) -> ShowRunReply | None: ...
    async def list_units(
        self, scope: LaunchScope, request: ListUnitsRequest
    ) -> ListUnitsReply | None: ...


def make_run_reads(rows: RunReads, registries: CompilerRegistries) -> tuple[OperationEntry, ...]:
    async def show_run(call: CallContext, request: ShowRunRequest) -> ShowRunReply | Refusal:
        row = await rows.show_run(scope_of(call), request.run_id)
        return row or operation_refusal(registries, "RUN_NOT_FOUND")

    async def list_units(call: CallContext, request: ListUnitsRequest) -> ListUnitsReply | Refusal:
        page = await rows.list_units(scope_of(call), request)
        return page or operation_refusal(registries, "RUN_NOT_FOUND")

    return _entries(show_run, list_units)


def run_read_entries(handler: Handler) -> tuple[OperationEntry, ...]:
    return _entries(handler, handler)


def _entries(show_run: Handler, list_units: Handler) -> tuple[OperationEntry, ...]:
    show = OperationEntry(
        name="show_run",
        mode="read",
        principals=frozenset({"person", "agent"}),
        person_only=False,
        features=("mc.observe-explain", "mc.run-control"),
        owner="Run ledger",
        request=ShowRunRequest,
        reply=ShowRunReply,
        group="launch_and_watch",
        summary=(
            "Show a run's status, result, unit counts by status and wait reason, and its last tick."
        ),
        surfaces=frozenset({"api", "mcp", "cli"}),
        document_field=None,
        handler=show_run,
    )

    units = OperationEntry(
        name="list_units",
        mode="read",
        principals=frozenset({"person", "agent"}),
        person_only=False,
        features=("mc.observe-explain", "mc.run-control"),
        owner="Run ledger",
        request=ListUnitsRequest,
        reply=ListUnitsReply,
        group="launch_and_watch",
        summary=(
            "List a run's units in address order with status, wait reason, "
            "release result and seven times."
        ),
        surfaces=frozenset({"api", "mcp", "cli"}),
        document_field=None,
        handler=list_units,
    )
    return show, units
