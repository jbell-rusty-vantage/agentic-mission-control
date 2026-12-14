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


@dataclass(frozen=True)
class ClaimedBatch:
    """Generations owned by this sink and late payloads that might already have committed."""

    id: UUID
    owner: DriverClaim
    observed: dict[str, int] = field(compare=False)
    attempts: dict[str, list[list[Mapping[str, JsonValue]]]] = field(
        default_factory=dict, compare=False
    )


class DriverSuperseded(Exception):
    """A later drive owns this provider session."""


class SessionRecorderPort(Protocol):
    async def record_permitted(
        self, scope: Scope, run_id: UUID, reader: UUID, prefix: str
    ) -> bool: ...

    async def run_feed(
        self, scope: Scope, run_id: UUID, reader: UUID, prefix: str, cursor: UUID | None, limit: int
    ) -> Mapping[str, JsonValue]: ...

    async def subscription_page(
        self,
        scope: Scope,
        run_id: UUID,
        reader: UUID,
        prefix: str,
        view: Mapping[str, JsonValue],
        cursor: UUID | None,
        through: UUID | None,
        history: bool,
        limit: int,
    ) -> Mapping[str, JsonValue]: ...

    async def set_record_grant(
        self,
        scope: Scope,
        run_id: UUID,
        person: UUID,
        reader: UUID,
        prefix: str,
        enabled: bool,
        purpose: str,
    ) -> Mapping[str, JsonValue]: ...

    async def read_stage_hold(
        self, scope: Scope, run_id: UUID, address: str, attempt: int, actor: UUID
    ) -> Mapping[str, JsonValue]: ...

    async def apply_request_answer(
        self, scope: Scope, request_ref: UUID, version: int, actor: UUID, choice: str
    ) -> Mapping[str, JsonValue]: ...

    async def attempt_answers(
        self, scope: Scope, run_id: RunId, address: str, attempt: int
    ) -> list[JsonValue]: ...

    async def inspect_output_edit(
        self, scope: Scope, request: UUID, actor: UUID, parent: UUID, digest: str
    ) -> Mapping[str, JsonValue]: ...
    async def confirm_output_edit(
        self,
        scope: Scope,
        request: UUID,
        actor: UUID,
        parent: UUID,
        digest: str,
        size: int,
        contract: str,
    ) -> Mapping[str, JsonValue]: ...
    async def committed_receipt(
        self,
        scope: Scope,
        run_id: RunId,
        address: str,
        attempt: int,
        source: str,
        revision: int,
        target: str,
    ) -> Mapping[str, JsonValue] | None: ...
    async def revision_position(
        self, scope: Scope, run_id: RunId, address: Address, attempt: int, revision_id: str
    ) -> int | None: ...
    async def output_revision(
        self,
        scope: Scope,
        run_id: RunId,
        address: str,
        attempt: int,
        output: str,
        revision: int,
        principal: UUID,
    ) -> Mapping[str, JsonValue] | None: ...
    async def append_entries(
        self,
        scope: Scope,
        run_id: RunId,
        unit_address: Address,
        attempt: int,
        session: int,
        sub: str | None,
        batch_id: UUID | ClaimedBatch,
        batch: Sequence[Mapping[str, JsonValue]],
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
