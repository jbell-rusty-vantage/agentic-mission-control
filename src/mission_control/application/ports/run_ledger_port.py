"""The run ledger's scoped reads and idempotent writes (05 §7.7)."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from mission_control.application.engine.run_reads import ShowRunReply, UnitLine
from mission_control.application.launch.launch_rows import LaunchScope
from mission_control.domain.engine.canonical_json import Hash
from mission_control.domain.engine.compiler.compile_types import Address
from mission_control.domain.engine.scheduler.decisions import Step
from mission_control.domain.engine.scheduler.state import (
    ConditionKind,
    QueueClass,
    RunResult,
    RunState,
    SavedOutput,
    SealedValues,
    SettlementClass,
    UnitStatus,
    WokeBy,
)
from mission_control.domain.engine.sealed_plan import InputRef, SealedPlan, WorkspaceSource
from mission_control.domain.engine.unit_wire import SealedPlanRow, UnitGate, UnitRef
from mission_control.domain.surface.edge_types import JsonValue


@dataclass(frozen=True)
class TickRecord:
    woke: tuple[WokeBy, ...]
    started_at: datetime
    load_ms: int
    step_ms: int
    units_loaded: int
    head_moved: int
    next_wake: datetime


@dataclass(frozen=True)
class AppliedWork:
    start: tuple[tuple[str, int, str, Hash, Hash, int], ...]
    cancel: tuple[tuple[str, int], ...]
    ended: RunResult | None
    next_wake: datetime
    more: bool
    repeated: bool
    scopes: tuple[str, ...] = ()


class LedgerRefusal(Exception):
    def __init__(self, code: str, detail: Mapping[str, JsonValue]) -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail


class RunLedgerPort(Protocol):
    async def claim_commands(
        self, unit: UnitRef, session: int, token: UUID, driver: tuple[int, int], known: list[str]
    ) -> JsonValue: ...
    async def mark_command_applied(
        self, unit: UnitRef, session: int, received: int, token: UUID, boundary: str
    ) -> JsonValue: ...
    async def workspace_snapshot(
        self, scope: LaunchScope, run_id: UUID, address: Address, attempt: int
    ) -> WorkspaceSource | None: ...
    async def run_overview(self, scope: LaunchScope, run_id: UUID) -> ShowRunReply | None: ...
    async def run_units(
        self,
        scope: LaunchScope,
        run_id: UUID,
        status: UnitStatus | None,
        after: str | None,
        limit: int,
    ) -> tuple[UnitLine, ...]: ...
    async def tick_reply(self, scope: LaunchScope, tick_id: UUID) -> AppliedWork | None: ...
    async def clear_hint(self, scope: LaunchScope, run_id: UUID, prefix: str) -> None: ...
    async def read_capacity(self) -> Mapping[QueueClass, int]: ...
    async def sealed_values(
        self, scope: LaunchScope, run_id: UUID
    ) -> tuple[SealedValues, str, Mapping[str, InputRef]] | None: ...
    async def load_state(
        self, scope: LaunchScope, run_id: UUID, prefix: str
    ) -> RunState | None: ...
    async def apply_decisions(
        self,
        scope: LaunchScope,
        run_id: UUID,
        prefix: str,
        tick_id: UUID,
        loaded_position: int,
        step: Step,
        plans: Sequence[SealedPlan],
        record: TickRecord,
        sealed: SealedValues,
    ) -> AppliedWork: ...
    async def unit_gate(self, unit: UnitRef) -> UnitGate: ...
    async def unit_plan(self, unit: UnitRef) -> SealedPlanRow: ...
    async def record_session_started(
        self,
        unit: UnitRef,
        session: int,
        configuration_hash: Hash,
        instruction_hash: Hash,
        tools_hash: Hash,
        placements: Sequence[Mapping[str, JsonValue]],
    ) -> bool: ...
    async def record_alive(self, unit: UnitRef) -> bool: ...
    async def record_unit_condition(
        self,
        unit: UnitRef,
        session: int,
        wait_id: str,
        condition: ConditionKind,
        workspace_hash: str | None = None,
    ) -> bool: ...
    async def settle_unit_attempt(
        self, unit: UnitRef, settlement: SettlementClass, outputs: Sequence[SavedOutput]
    ) -> bool: ...
    async def claim_hint(self, unit: UnitRef) -> bool: ...
    async def report_capacity(
        self, process: str, queue_class: QueueClass, slots: int, free: int
    ) -> None: ...
