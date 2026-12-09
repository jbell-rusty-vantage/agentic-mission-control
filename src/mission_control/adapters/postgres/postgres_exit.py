"""The exit's store on the login `mc_exit` (10, 7.8 and section 8): whose connection, the ceiling,
the events.

`read_sandbox_exit` is installation-scoped: the exit learns the tenant from the row its caller's
address names, and binds that tenant for every other call. A database that cannot be reached is
`StoreUnavailable("database")`, which the exit answers 503 `unavailable`.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Protocol
from uuid import UUID

from mission_control.adapters.postgres.scope import LoginPool, Scope
from mission_control.adapters.postgres.wrappers import functions, reads
from mission_control.adapters.sandbox.exit.exit_proxy import SandboxAtAddress
from mission_control.application.ports.blob_custody_port import BlobScope
from mission_control.domain.sandbox.sandbox_rules import SecretGrant
from mission_control.domain.surface.edge_types import TenantId


def _scope(tenant: str, application: str) -> Scope:
    return Scope(tenant=TenantId(UUID(tenant)), application=application)


def _grant(value: Mapping[str, Any]) -> SecretGrant:
    return SecretGrant(
        name=str(value["name"]),
        hosts=tuple(str(h) for h in value["hosts"]),
        header=str(value["header"]),
        format=str(value["format"]),
    )


class PresentSecrets(Protocol):
    """7.5's `resolve_present`: a name missing, archived or not opening is left out."""

    async def resolve_present(
        self, scope: BlobScope, names: Sequence[str]
    ) -> Mapping[str, Any]: ...


class PostgresExit:
    """The exit's `ExitStore` on `mc_exit` (7.8 steps 1, 3, 5 and 7)."""

    def __init__(self, pool: LoginPool, secrets: PresentSecrets) -> None:
        self.pool = pool
        self.secrets = secrets

    async def open_secrets(
        self, tenant: str, application: str, names: Sequence[str]
    ) -> Mapping[str, tuple[str, tuple[str, ...]]]:
        """Each present key with the hosts its owner lists for it now; the exit holds it at most
        `EXIT_CACHE_SECONDS`."""
        scope = BlobScope(TenantId(UUID(tenant)), application)
        found = await self.secrets.resolve_present(scope, list(names))
        return {name: (opened.value, tuple(opened.hosts)) for name, opened in found.items()}

    async def sandbox_at(self, address: str) -> SandboxAtAddress | None:
        found = await functions.read_sandbox_exit(self.pool, address)
        if not found:
            return None
        return SandboxAtAddress(
            tenant=str(found["tenant_id"]),
            application=str(found["application"]),
            id=str(found["id"]),
            hosts=tuple(str(h) for h in found["hosts"]),
            grants=tuple(_grant(g) for g in found["grants"]),
        )

    async def ceiling(self, tenant: str, application: str) -> tuple[str, ...]:
        rows = await reads.show_host_ceiling(self.pool, _scope(tenant, application), UUID(tenant))
        return tuple(rows[0].hosts) if rows else ("*",)

    async def append_events(
        self, tenant: str, application: str, events: Sequence[Mapping[str, Any]]
    ) -> int:
        written = await functions.append_exit_events(
            self.pool, _scope(tenant, application), UUID(tenant), list(events)
        )
        return int(written)
