"""The blob rows on the process's own login (07 §7.4)."""

from __future__ import annotations

import asyncio
from typing import cast

from mission_control.adapters.postgres.contract_errors import record_refusals
from mission_control.adapters.postgres.scope import LoginPool, Scope
from mission_control.adapters.postgres.wrappers import functions, reads
from mission_control.application.ports.blob_custody_port import BlobRow, BlobScope
from mission_control.domain.surface.edge_types import TenantId


class PostgresBlobCustody:
    def __init__(self, pool: LoginPool) -> None:
        self.pool = pool
        self._applications: dict[TenantId, str] = {}
        self._resolve = asyncio.Lock()

    async def application_of(self, tenant: TenantId) -> str:
        if tenant not in self._applications:
            async with self._resolve:
                if tenant not in self._applications:
                    with record_refusals():
                        self._applications[tenant] = await functions.tenant_application(
                            self.pool, tenant
                        )
        return self._applications[tenant]

    async def state(self, scope: BlobScope, digest: str) -> BlobRow | None:
        rows = await reads.blob_state(self.pool, Scope(scope.tenant, scope.application), digest)
        if not rows:
            return None
        (row,) = rows
        return BlobRow(row.state, row.size, row.media_type, row.data_class, row.outside)

    async def record(
        self,
        scope: BlobScope,
        digest: str,
        size: int,
        media_type: str,
        data_class: str | None,
        outside: bool,
    ) -> str | None:
        with record_refusals():
            recorded = await functions.record_blob(
                self.pool,
                Scope(scope.tenant, scope.application),
                digest,
                size,
                media_type,
                data_class,
                outside,
            )
            return cast(str | None, recorded)

    async def mark_lost(self, scope: BlobScope, digest: str) -> str | None:
        lost = await functions.mark_blob_lost(
            self.pool, Scope(scope.tenant, scope.application), digest
        )
        return cast(str | None, lost)
