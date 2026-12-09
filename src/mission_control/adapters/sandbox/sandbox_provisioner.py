"""The Sandbox provisioner: A2 `provide`, A3 snapshot and restore, A4 release and sweep (10, 7.6).

Work process only. A sandbox is named by `sandbox_id` of its attempt, so any activity of the
attempt, on any worker, names the same sandbox and no session state carries it (R-10-7). Its row
is written only through the contract's `claim_sandbox` and `set_sandbox_state`.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Protocol

from mission_control.application.people.secrets_module import SecretUnavailable
from mission_control.application.ports.faults import ServiceUnavailable
from mission_control.application.ports.provider_port import ProviderRefused
from mission_control.application.ports.sandbox_provisioner_port import (
    ArchiveTooLarge,
    ExitAccess,
    RecipeFailed,
    SandboxHandle,
    SandboxProvider,
    SandboxRows,
)
from mission_control.domain.engine.unit_wire import UnitRef
from mission_control.domain.sandbox.sandbox_configuration import SandboxConfig
from mission_control.domain.sandbox.sandbox_rules import (
    SWEEP_ROWS,
    SandboxRef,
    SandboxSpec,
    SnapshotRef,
    sandbox_id,
)
from mission_control.domain.surface.edge_types import TenantId

PUT_LIMIT = 1 << 30  # 07's limit of one object, the largest workspace snapshot


class BlobStore(Protocol):
    async def put(self, tenant: TenantId, data: bytes, media: str) -> str: ...
    async def get(self, tenant: TenantId, digest: str) -> bytes: ...


class SandboxProvisioner:
    def __init__(
        self,
        providers: Mapping[str, SandboxProvider],
        rows: SandboxRows,
        custody: BlobStore,
        exit_access: ExitAccess | None = None,
    ) -> None:
        self.providers = providers
        self.rows = rows
        self.custody = custody
        self.exit_access = exit_access

    @staticmethod
    def ref_of(unit: UnitRef, provider: str) -> SandboxRef:
        return SandboxRef(
            provider, sandbox_id(str(unit.tenant), str(unit.run_id), unit.address, unit.attempt)
        )

    def handle(self, unit: UnitRef, ref: SandboxRef) -> SandboxHandle:
        return self.providers[ref.provider].handle(TenantId(unit.tenant), ref)

    async def provide(self, unit: UnitRef, sandbox: SandboxConfig) -> SandboxRef:
        tenant, app = TenantId(unit.tenant), unit.application
        provider = self.providers[sandbox.provider]
        ref = self.ref_of(unit, sandbox.provider)
        row = await self.rows.claim(
            tenant,
            app,
            ref,
            str(unit.run_id),
            unit.address,
            unit.attempt,
            sandbox.recipe_hash,
            sandbox.size,
            sandbox.network,
            sandbox.hosts,
            [
                {"name": g.name, "hosts": list(g.hosts), "header": g.header, "format": g.format}
                for g in sandbox.secrets
            ],
        )
        if row.state in ("released", "failed"):
            raise ProviderRefused("SANDBOX_UNAVAILABLE", "lost")
        for _ in range(3):
            found = await provider.find(tenant, ref)
            if found == "running":
                address = None if row.state == "running" else await provider.resume(tenant, ref)
                if row.state != "running":
                    await self.rows.set_state(tenant, app, ref.id, "running", address)
                return ref
            if found == "stopped":
                if row.state == "starting":
                    await provider.release(tenant, ref)  # it never ran: a start cut short
                else:
                    address = await provider.resume(tenant, ref)
                    await self.rows.set_state(tenant, app, ref.id, "running", address)
                    return ref
            elif row.state in ("running", "stopped"):
                await self.rows.set_state(tenant, app, ref.id, "failed")
                raise ProviderRefused("SANDBOX_UNAVAILABLE", "lost")
            try:
                prepared = await provider.prepared(tenant, sandbox.recipe_hash) or (
                    await provider.prepare(
                        tenant, sandbox.recipe, sandbox.recipe_hash, str(unit.run_id)
                    )
                )
            except RecipeFailed as error:
                await self.rows.set_state(tenant, app, ref.id, "failed")
                refused = ProviderRefused("SANDBOX_UNAVAILABLE", "recipe")
                refused.add_note(f"setup command {error.index}: {error.tail[-500:]}")
                raise refused from error
            spec = SandboxSpec(
                ref,
                tenant,
                sandbox.recipe,
                sandbox.recipe_hash,
                sandbox.size,
                sandbox.network,
                sandbox.hosts,
                sandbox.secrets,
                tuple(sorted(sandbox.env.items())),
                unit.application,
            )
            exit_access = (
                self.exit_access
                if sandbox.network == "networked" and provider.key == "docker"
                else None
            )
            address = await provider.start(spec, prepared, exit_access)
            await self.rows.set_state(tenant, app, ref.id, "running", address)
            return ref
        raise ProviderRefused("SANDBOX_UNAVAILABLE", "lost")

    async def attempt_ref(self, unit: UnitRef) -> SandboxRef | None:
        row = await self.rows.of_attempt(
            TenantId(unit.tenant), unit.application, str(unit.run_id), unit.address, unit.attempt
        )
        return SandboxRef(row.provider, row.id) if row else None

    async def snapshot_workspace(self, unit: UnitRef, ref: SandboxRef) -> SnapshotRef:
        tenant = TenantId(unit.tenant)
        try:
            archive = await self.providers[ref.provider].archive(tenant, ref, PUT_LIMIT)
        except ArchiveTooLarge as error:
            raise ProviderRefused("SNAPSHOT_TOO_LARGE") from error
        digest = await self.custody.put(tenant, archive, "application/x-tar")
        return SnapshotRef(digest, len(archive))  # type: ignore[arg-type]

    async def restore_workspace(self, unit: UnitRef, ref: SandboxRef, snap: SnapshotRef) -> None:
        tenant = TenantId(unit.tenant)
        data = await self.custody.get(tenant, snap.hash)
        await self.providers[ref.provider].unpack(tenant, ref, data)

    async def stop(self, unit: UnitRef, ref: SandboxRef) -> None:
        await self.providers[ref.provider].stop(TenantId(unit.tenant), ref)
        await self.rows.set_state(TenantId(unit.tenant), unit.application, ref.id, "stopped")

    async def resume(self, unit: UnitRef, ref: SandboxRef) -> None:
        address = await self.providers[ref.provider].resume(TenantId(unit.tenant), ref)
        await self.rows.set_state(
            TenantId(unit.tenant), unit.application, ref.id, "running", address
        )

    async def release_attempt(self, unit: UnitRef) -> None:
        tenant, app = TenantId(unit.tenant), unit.application
        row = await self.rows.of_attempt(tenant, app, str(unit.run_id), unit.address, unit.attempt)
        if row is None:
            return
        if row.state not in ("released", "failed"):
            await self.rows.set_state(tenant, app, row.id, "released")
        provider = self.providers.get(row.provider)
        if provider is not None:
            await provider.release(tenant, SandboxRef(row.provider, row.id))

    async def sweep_engine(self) -> int:
        """A4 at a work process's start: each tenant's orphaned rows, then its stray sandboxes.
        Only this installation's tenants: an engine shared with another installation holds
        sandboxes of tenants this database does not know, and those are not this one's to sweep."""
        from uuid import UUID

        released = 0
        for provider in self.providers.values():
            scopes = getattr(provider, "scopes", None)
            for tenant, application in await scopes() if scopes else ():
                held = TenantId(UUID(tenant))
                if not await self.rows.holds_tenant(held, application):
                    continue
                released += await self.sweep_sandboxes(held, application, SWEEP_ROWS, True)
        return released

    async def sweep_sandboxes(
        self, tenant: TenantId, application: str, rows: int, listed: bool
    ) -> int:
        released = 0
        for row in await self.rows.orphans(tenant, application, rows):
            if row.state not in ("released", "failed"):
                await self.rows.set_state(tenant, application, row.id, "released")
            provider = self.providers.get(row.provider)
            if provider is not None:
                await provider.release(tenant, SandboxRef(row.provider, row.id))
                released += 1
        if listed:
            for key, provider in self.providers.items():
                try:
                    ids = await provider.running(tenant)
                except (ProviderRefused, ServiceUnavailable, SecretUnavailable):
                    continue  # a hosted provider whose key this tenant has not stored, or down
                if not ids:
                    continue
                known = {r.id: r for r in await self.rows.known(tenant, application, ids)}
                for sandbox in ids:
                    held = known.get(sandbox)
                    if held is None or held.state in ("released", "failed"):
                        await provider.release(tenant, SandboxRef(key, sandbox))
                        released += 1
        return released
