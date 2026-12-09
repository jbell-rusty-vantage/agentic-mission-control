"""The `sandbox` rows through the contract's functions and reads (10, section 8), on `mc_unit`."""

from __future__ import annotations

from collections.abc import Sequence
from typing import cast
from uuid import UUID

import asyncpg

from mission_control.adapters.postgres.scope import LoginPool, Scope
from mission_control.adapters.postgres.wrappers import functions, reads
from mission_control.application.ports.sandbox_provisioner_port import SandboxRow
from mission_control.domain.engine.canonical_json import Hash
from mission_control.domain.json_value import JsonValue
from mission_control.domain.sandbox.sandbox_rules import SandboxRef, SandboxState
from mission_control.domain.surface.edge_types import TenantId


class PostgresSandboxRows:
    def __init__(self, pool: LoginPool) -> None:
        self.pool = pool

    async def claim(
        self,
        tenant: TenantId,
        application: str,
        ref: SandboxRef,
        run_id: str,
        address: str,
        attempt: int,
        recipe_hash: Hash,
        size: str,
        network: str,
        hosts: Sequence[str],
        grants: object,
    ) -> SandboxRow:
        row = await functions.claim_sandbox(
            self.pool,
            Scope(tenant, application),
            tenant,
            ref.id,
            ref.provider,
            UUID(run_id),
            address,
            attempt,
            recipe_hash,
            size,
            network,
            list(hosts),
            cast(JsonValue, grants),
        )
        return SandboxRow(str(row["id"]), str(row["provider"]), cast(SandboxState, row["state"]))

    async def set_state(
        self,
        tenant: TenantId,
        application: str,
        sandbox: str,
        state: SandboxState,
        address: str | None = None,
    ) -> None:
        await functions.set_sandbox_state(
            self.pool, Scope(tenant, application), tenant, sandbox, state, address
        )

    async def of_attempt(
        self, tenant: TenantId, application: str, run_id: str, address: str, attempt: int
    ) -> SandboxRow | None:
        rows = await reads.attempt_sandbox(
            self.pool, Scope(tenant, application), tenant, UUID(run_id), address, attempt
        )
        return (
            SandboxRow(rows[0].id, rows[0].provider, cast(SandboxState, rows[0].state))
            if rows
            else None
        )

    async def orphans(self, tenant: TenantId, application: str, limit: int) -> Sequence[SandboxRow]:
        rows = await reads.orphan_sandboxes(self.pool, Scope(tenant, application), tenant, limit)
        return [SandboxRow(r.id, r.provider, "running") for r in rows]

    async def known(
        self, tenant: TenantId, application: str, ids: Sequence[str]
    ) -> Sequence[SandboxRow]:
        # No read gives rows by id at 1.6.55: an id the engine holds is taken as live, so the
        # listed sweep never removes a sandbox an attempt may still use.
        return [SandboxRow(i, "docker", "running") for i in ids]

    async def holds_tenant(self, tenant: TenantId, application: str) -> bool:
        """Whether this installation holds the tenant and its application. One Docker Engine may
        serve several installations, whose sandboxes carry tenants this database does not know."""
        try:
            held = await functions.tenant_application(self.pool, tenant)
        except asyncpg.PostgresError as error:
            if getattr(error, "sqlstate", None) == "MC712":  # TENANT_UNKNOWN
                return False
            raise
        return str(held) == application
