"""Map the generated record wrappers on the calling process's login (07 section 8)."""

from collections.abc import Mapping, Sequence
from typing import Any, cast
from uuid import UUID

import asyncpg

from mission_control.adapters.postgres.contract_errors import contract_refusal, record_refusals
from mission_control.adapters.postgres.scope import LoginPool, in_transaction
from mission_control.adapters.postgres.scope import Scope as DatabaseScope
from mission_control.adapters.postgres.wrappers import functions, reads, row_types
from mission_control.application.ports.blob_custody_port import BlobScope as Scope
from mission_control.application.ports.session_recorder_port import (
    BatchOpenings,
    DriverClaim,
    DriverSuperseded,
)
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


async def _lock_driver(
    pool: LoginPool,
    scope: DatabaseScope,
    owner: DriverClaim,
    batch: Sequence[Mapping[str, JsonValue]],
) -> bool:
    thread, original = owner
    driver = original
    while True:
        try:
            await functions.claim_provider_session(pool, scope, thread, *driver)
            return driver == original
        except asyncpg.PostgresError as error:
            refusal = contract_refusal(error)
            if not refusal or refusal[0] != "checkpoint_driver_superseded":
                raise
            if any(op.get("op") == "abandon_open" for op in batch):
                raise DriverSuperseded from error
            # Hold the actual current claim while looking up and appending keyed rows.
            # Retry if a newer claim arrived in between.
            drive, retry = refusal[1]["driver"]
            driver = drive, retry


async def _late_operations(
    pool: LoginPool,
    scope: DatabaseScope,
    run_id: RunId,
    address: str,
    batch: Sequence[Mapping[str, JsonValue]],
    observed: Mapping[str, int],
    use_wire_counts: bool,
) -> list[Mapping[str, JsonValue]]:
    keys = [
        key
        for op in batch
        if op.get("op") in ("close", "abandon")
        and isinstance(key := op.get("key"), str)
        and key not in observed
    ]
    present = (
        {row.key for row in await reads.entries_by_key(pool, scope, run_id, address, keys)}
        if keys
        else set()
    )
    late = []
    for op in batch:
        key = op.get("key")
        if op.get("op") in ("close", "abandon") and isinstance(key, str):
            count = observed.get(key)
            if count is None:
                wire = op.get("reopened")
                if use_wire_counts and isinstance(wire, int):
                    count = wire
                elif key in present:
                    count = -1  # The old sink never acquired this opening.
            op = {**op, "reopened": count}
        late.append(op)
    return late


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
        *,
        owner: DriverClaim | None = None,
        openings: BatchOpenings | None = None,
    ) -> AppendResult:
        db_scope = _scope(scope)

        async def write(pool: LoginPool, operations: Sequence[Mapping[str, JsonValue]]) -> Any:
            return await functions.append_entries(
                pool,
                db_scope,
                run_id,
                unit_address,
                attempt,
                session,
                sub,
                batch_id,
                list(operations),
            )

        async def append(pool: LoginPool) -> Any:
            if owner is None:
                return await write(pool, batch)
            if await _lock_driver(pool, db_scope, owner, batch):
                return await write(pool, batch)
            generation = openings if openings is not None else BatchOpenings({})
            address = f"{unit_address}/attempt:{attempt}/session:{session}"
            if sub:
                address += f"/{sub}"
            late = await _late_operations(
                pool, db_scope, run_id, address, batch, generation.observed, openings is None
            )
            # Only this newly checked shape may create a receipt. Earlier attempts can
            # be replayed safely once MC713 confirms that the batch already committed.
            if late not in generation.attempts:
                generation.attempts.append(late)
            try:
                return await write(pool, late)
            except asyncpg.PostgresError as error:
                if error.sqlstate != "MC713":
                    raise
                for prior in [*reversed(generation.attempts), batch]:
                    if prior == late:
                        continue
                    try:
                        return await write(pool, prior)
                    except asyncpg.PostgresError as mismatch:
                        if mismatch.sqlstate != "MC713":
                            raise
                raise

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
