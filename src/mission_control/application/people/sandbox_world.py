"""`SandboxWorld` (10, 7.3): the lookup `sandbox_rules` reads, registered by `bootstrap/`.

It gives, for every document, the tenant's secrets by name with their states and hosts (never a
value), its host ceiling, and Mission Control's own host names (`MC_OWN_HOSTS`). The sandbox
providers' key is MCB-29's.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from uuid import UUID

from mission_control.application.people.secrets_module import SecretsModule
from mission_control.application.ports.blob_custody_port import BlobScope as Scope
from mission_control.domain.engine.compiler.compile_types import TenantId
from mission_control.domain.surface.edge_types import TenantId as EdgeTenant


class SandboxWorld:
    def __init__(self, secrets: SecretsModule, application: str, own_hosts: Sequence[str]) -> None:
        self.secrets = secrets
        self.application = application
        self.own_hosts = tuple(own_hosts)

    async def read(self, tenant: TenantId, keys: Sequence[str]) -> Mapping[str, object]:
        world: dict[str, object] = {"own_hosts": list(self.own_hosts)}
        if {"secrets", "ceiling"} & set(keys):
            world.update(
                await self.secrets.world(Scope(EdgeTenant(UUID(str(tenant))), self.application))
            )
        return {key: world.get(key) for key in keys}
