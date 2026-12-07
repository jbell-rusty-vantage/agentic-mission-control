"""One scoped transaction per draft check, and the three reads of 03 §8."""

from __future__ import annotations

from collections.abc import Sequence
from typing import cast
from uuid import UUID

from mission_control.adapters.postgres.scope import LoginPool, scope_of
from mission_control.adapters.postgres.wrappers import functions, reads, row_types
from mission_control.domain.engine.canonical_json import hash_canonical
from mission_control.domain.engine.compiler.compile_types import Lock, WorldRead
from mission_control.domain.engine.compiler.findings import OpenItem, Refusal
from mission_control.domain.engine.compiler.findings import Warning as CompilerWarning
from mission_control.domain.surface.edge_types import CallContext
from mission_control.domain.surface.surface_generator import to_json


class PostgresCheckResults:
    def __init__(self, pool: LoginPool) -> None:
        self.pool = pool

    async def record_check(
        self,
        call: CallContext,
        workflow_id: UUID,
        manifest_hash: str,
        world_read: WorldRead,
        outcome: str,
        refusals: Sequence[Refusal],
        open_items: Sequence[OpenItem],
        warnings: Sequence[CompilerWarning],
        forecast_hash: str | None,
        lock: Lock | None,
    ) -> UUID:
        findings, items, notices = to_json(refusals), to_json(open_items), to_json(warnings)
        actors, authority = to_json(call.actor_chain), to_json(call.authority)
        lock_hash = lock.hash if lock else None
        result_hash = hash_canonical(
            {
                "tenant_id": call.tenant,
                "workflow_id": workflow_id,
                "manifest_hash": manifest_hash,
                "release": world_read.release,
                "catalog_generation": world_read.catalog_generation,
                "provider_table_version": world_read.provider_table_version,
                "outcome": outcome,
                "refusals": findings,
                "open_items": items,
                "warnings": notices,
                "forecast_hash": forecast_hash,
                "lock_hash": lock_hash,
                "subject_id": call.subject,
                "actor_chain": actors,
                "authority": authority,
            }
        )
        check_id = await functions.record_check(
            self.pool,
            scope_of(call),
            call.tenant,
            workflow_id,
            manifest_hash,
            result_hash,
            world_read.release,
            world_read.catalog_generation,
            world_read.provider_table_version,
            outcome,
            findings,
            items,
            notices,
            forecast_hash,
            lock_hash,
            to_json(lock.entries) if lock else None,
            call.subject,
            actors,
            authority,
        )
        return cast(UUID, check_id)

    async def check_result_by_manifest(
        self,
        call: CallContext,
        manifest_hash: str,
        limit: int,
    ) -> list[row_types.CheckResultByManifestRow]:
        return await reads.check_result_by_manifest(
            self.pool, scope_of(call), call.tenant, manifest_hash, limit
        )

    async def check_result_by_lock(
        self,
        call: CallContext,
        lock_hash: str,
        workflow_id: UUID,
        manifest_hash: str,
    ) -> row_types.CheckResultByLockRow | None:
        rows = await reads.check_result_by_lock(
            self.pool,
            scope_of(call),
            call.tenant,
            lock_hash,
            workflow_id,
            manifest_hash,
            call.catalog_principal if call.authority.get("grant") == "scoped" else None,
        )
        return next(iter(rows), None)

    async def lock_by_hash(
        self, call: CallContext, lock_hash: str
    ) -> row_types.LockByHashRow | None:
        rows = await reads.lock_by_hash(self.pool, scope_of(call), call.tenant, lock_hash)
        return next(iter(rows), None)
