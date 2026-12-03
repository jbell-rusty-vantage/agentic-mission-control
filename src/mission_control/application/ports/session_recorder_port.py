"""Database operations used by the session recorder (07 §7.1)."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Protocol
from uuid import UUID

from mission_control.application.ports.blob_custody_port import BlobScope as Scope
from mission_control.domain.engine.compiler.compile_types import Address
from mission_control.domain.engine.scheduler.state import RunId, SavedOutput
from mission_control.domain.json_value import JsonValue
from mission_control.domain.record.entry_types import AppendResult, EntryRow

type DriverClaim = tuple[str, tuple[int, int]]


@dataclass
class BatchOpenings:
    """Generations owned by this sink and late payloads that might already have committed."""

    observed: dict[str, int]
    attempts: list[list[Mapping[str, JsonValue]]] = field(default_factory=list)


class DriverSuperseded(Exception):
    """A later drive owns this provider session."""


class SessionRecorderPort(Protocol):
    async def append_entries(
        self,
        scope: Scope,
        run_id: RunId,
        unit_address: Address,
        attempt: int,
        session: int,
        sub: str | None,
        batch_id: UUID,
        batch: Sequence[Mapping[str, JsonValue]],
        *,
        owner: DriverClaim | None = None,
        openings: BatchOpenings | None = None,
    ) -> AppendResult: ...
    async def entries_by_key(
        self, scope: Scope, run_id: RunId, session_address: str, keys: Sequence[str]
    ) -> tuple[EntryRow, ...]: ...
    async def newest_fault(
        self, scope: Scope, run_id: RunId, session_address: str, kinds: Sequence[str]
    ) -> EntryRow | None: ...
    async def session_entries(
        self, scope: Scope, run_id: RunId, session_address: str, after_seq: int | None, limit: int
    ) -> tuple[EntryRow, ...]: ...
    async def unit_entries(
        self,
        scope: Scope,
        run_id: RunId,
        address_prefix: str,
        after_position: int | None,
        limit: int,
    ) -> tuple[EntryRow, ...]: ...
    async def run_sessions(self, scope: Scope, run_id: RunId) -> tuple[str, ...]: ...
    async def attempt_outputs(
        self, scope: Scope, run_id: RunId, unit_address: Address, attempt: int
    ) -> tuple[SavedOutput, ...]: ...
