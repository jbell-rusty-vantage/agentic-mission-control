"""Map the generated record wrappers on the calling process's login (07 section 8)."""

from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, cast
from uuid import UUID

from mission_control.adapters.postgres.contract_errors import record_refusals
from mission_control.adapters.postgres.scope import LoginPool, in_transaction
from mission_control.adapters.postgres.scope import Scope as DatabaseScope
from mission_control.adapters.postgres.wrappers import functions, reads, row_types
from mission_control.application.ports.blob_custody_port import BlobScope as Scope
from mission_control.domain.engine.canonical_json import Hash
from mission_control.domain.engine.compiler.compile_types import Address
from mission_control.domain.engine.scheduler.state import RunId, SavedOutput
from mission_control.domain.json_value import JsonValue
from mission_control.domain.record.entry_types import (
    AbandonReason,
    AppendedEntry,
    AppendResult,
    BodyPointer,
    BodyState,
    CatalogUse,
    EntryActor,
    EntryRow,
    EntryState,
    Level,
    OpResult,
    Terms,
    Trust,
)

Row = (
    row_types.EntriesByKeyRow
    | row_types.SessionNewestFaultRow
    | row_types.UnitEntriesRow
    | row_types.SessionEntriesRow
)


def _scope(scope: Scope) -> DatabaseScope:
    return DatabaseScope(scope.tenant, scope.application)


def _entry(row: Row) -> EntryRow:
    body = None
    if row.body_hash is not None:
        if row.body_size is None or row.body_media_type is None or row.body_state is None:
            raise ValueError("incomplete entry body")
        body = BodyPointer(
            Hash(row.body_hash), row.body_size, row.body_media_type, cast(BodyState, row.body_state)
        )
    if row.position is None:
        raise ValueError("entry without committed position")
    return EntryRow(
        key=row.key,
        kind=row.kind,
        kind_version=row.kind_version,
        address=row.address,
        seq=row.seq,
        position=row.position,
        state=cast(EntryState, row.state),
        time=row.time,
        actor=EntryActor(**row.actor),
        facts=row.facts,
        body=body,
        inline=row.body_inline,
        excerpt=row.excerpt,
        uses=tuple(CatalogUse(**u) for u in row.uses),
        after_point=row.after_point,
        cause=row.cause,
        trust=cast(Trust, row.trust),
        data_class=row.data_class,
        level=cast(Level | None, row.level),
        level_note=row.level_note,
        terms=cast(Terms | None, row.terms),
        filled_in=row.filled_in,
        reopened=row.reopened,
        abandoned_reason=cast(AbandonReason | None, row.abandoned_reason),
        recorded_at=row.recorded_at,
    )


class DriverSuperseded(Exception):
    """A later drive owns this provider session."""


# Graph tasks inherit this claim. Ledger writes outside the provider drive stay independent.
_driver: ContextVar[tuple[str, tuple[int, int]] | None] = ContextVar("record_driver", default=None)


@contextmanager
def record_driver(thread: str, driver: tuple[int, int]) -> Iterator[None]:
    token = _driver.set((thread, driver))
    try:
        yield
    finally:
        _driver.reset(token)


class PostgresSessionRecorder:
    def __init__(self, pool: LoginPool) -> None:
        self.pool = pool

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
    ) -> AppendResult:
        owner = _driver.get()
        db_scope = _scope(scope)

        async def append(pool: LoginPool) -> Any:
            if owner is not None:
                thread, driver = owner
                try:
                    await functions.claim_provider_session(pool, db_scope, thread, *driver)
                except Exception as error:
                    if getattr(error, "message", None) == "checkpoint_driver_superseded":
                        raise DriverSuperseded from error
                    raise
            return await functions.append_entries(
                pool, db_scope, run_id, unit_address, attempt, session, sub, batch_id, list(batch)
            )

        with record_refusals():
            reply = await in_transaction(self.pool, append) if owner else await append(self.pool)
        return AppendResult(
            UUID(reply["batch_id"]),
            tuple(OpResult(**op) for op in reply["ops"]),
            tuple(AppendedEntry(**row) for row in reply["entries"]),
            reply["abandoned"],
        )

    async def entries_by_key(
        self, scope: Scope, run_id: RunId, session_address: str, keys: Sequence[str]
    ) -> tuple[EntryRow, ...]:
        rows = await reads.entries_by_key(
            self.pool, _scope(scope), run_id, session_address, list(keys)
        )
        return tuple(_entry(row) for row in rows)

    async def newest_fault(
        self, scope: Scope, run_id: RunId, session_address: str, kinds: Sequence[str]
    ) -> EntryRow | None:
        rows = await reads.session_newest_fault(
            self.pool, _scope(scope), run_id, session_address, list(kinds)
        )
        return _entry(rows[0]) if rows else None

    async def session_entries(
        self, scope: Scope, run_id: RunId, session_address: str, after_seq: int | None, limit: int
    ) -> tuple[EntryRow, ...]:
        rows = await reads.session_entries(
            self.pool, _scope(scope), run_id, session_address, after_seq, limit
        )
        return tuple(_entry(row) for row in rows)

    async def unit_entries(
        self,
        scope: Scope,
        run_id: RunId,
        address_prefix: str,
        after_position: int | None,
        limit: int,
    ) -> tuple[EntryRow, ...]:
        rows = await reads.unit_entries(
            self.pool, _scope(scope), run_id, address_prefix, after_position, limit
        )
        return tuple(_entry(row) for row in rows)

    async def run_sessions(self, scope: Scope, run_id: RunId) -> tuple[str, ...]:
        return tuple(r.address for r in await reads.run_sessions(self.pool, _scope(scope), run_id))

    async def attempt_outputs(
        self, scope: Scope, run_id: RunId, unit_address: Address, attempt: int
    ) -> tuple[SavedOutput, ...]:
        rows = await reads.attempt_outputs(self.pool, _scope(scope), run_id, unit_address, attempt)
        result = []
        for row in rows:
            if row.name is None or row.hash is None or row.size is None:
                raise ValueError("incomplete output_submitted entry")
            result.append(
                SavedOutput(row.name, Hash(row.hash), row.size, row.media_type, row.facts or {})
            )
        return tuple(result)
