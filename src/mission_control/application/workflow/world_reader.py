"""Read a compiler world at one catalog generation and provider table version.

DraftCompiler and StageFit ask WorldReader for a snapshot. It resolves the compiler's needs
through catalog, provider table and registered lookup ports.
"""

from collections import defaultdict
from collections.abc import Awaitable, Mapping, Sequence
from dataclasses import replace
from typing import Literal
from uuid import UUID

from mission_control.application.ports.world_port import CatalogReads, Lookup, ProviderTableReads
from mission_control.domain.engine.canonical_json import Hash
from mission_control.domain.engine.compiler.compile_types import (
    CatalogItem,
    CatalogSlice,
    CompileWorld,
    Lock,
    PrincipalId,
    ProviderTableSlice,
    ResolvedStage,
    TenantId,
    WorldNeed,
    WorldRead,
)
from mission_control.domain.engine.compiler.compiler import Compiler
from mission_control.domain.engine.compiler.manifest_types import Ref
from mission_control.domain.surface.edge_types import PrincipalId as CatalogViewer
from mission_control.domain.surface.edge_types import TenantId as CatalogTenant
from mission_control.release import RELEASE

SNAPSHOT_ATTEMPTS = 3  # Retry a changing catalog or provider table before refusing the read.
MAX_NEED_ROUNDS = 9  # Eight fetches followed by a final check that all needs were resolved.


class WorldUnavailable(Exception):
    """A source failed to provide one consistent view of the world."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class WorldIncomplete(RuntimeError):
    """The compiler is still asking for names after eight reads."""


async def _or_unavailable[T](source: str, result: Awaitable[T]) -> T:
    try:
        return await result
    except Exception as error:
        raise WorldUnavailable(source) from error


class WorldReader:
    """Read catalog items, provider cells and lookups needed by the compiler and stage fit."""

    def __init__(
        self, compiler: Compiler, catalog: CatalogReads, providers: ProviderTableReads
    ) -> None:
        self.compiler = compiler
        self.catalog = catalog
        self.providers = providers
        self.lookups: dict[str, Lookup] = {}

    def register_lookup(self, check: str, lookup: Lookup) -> None:
        """Register the source of lookup keys for one compiler check.

        Args:
            check: Name used by the compiler to request keys.
            lookup: Source that resolves those keys within a tenant.

        Raises:
            ValueError: A source has already been registered for the check.
        """
        if check in self.lookups:
            raise ValueError(f"lookup registered twice for {check}")
        self.lookups[check] = lookup

    async def for_draft(
        self,
        document: bytes,
        tenant: UUID | str,
        viewer: UUID | str,
        providers: Literal["named", "all"] = "named",
    ) -> CompileWorld:
        """Resolve a draft against one catalog generation and provider table version.

        Args:
            document: The manifest bytes to resolve.
            tenant: The tenant holding the catalog.
            viewer: The principal whose catalog grants apply.
            providers: Resolve the named providers, or all providers for a fit comparison.

        Returns:
            A compiler world containing the requested items and provider cells.

        Raises:
            WorldUnavailable: The sources failed or changed on every attempt.
            WorldIncomplete: The compiler still requested data after the last fetch.
        """
        return await self._read_consistent_world(
            document,
            TenantId(str(tenant)),
            PrincipalId(str(viewer)),
            None,
            None,
            providers == "all",
        )

    async def for_lock(
        self,
        document: bytes,
        lock: Lock,
        tenant: TenantId,
        viewer: PrincipalId,
        host: ResolvedStage | None = None,
    ) -> CompileWorld:
        """Resolve the entries pinned by a passing check.

        Args:
            document: The manifest bytes to resolve.
            lock: The recorded pins for this workflow.
            tenant: The tenant holding the locked items.
            viewer: The principal whose catalog grants apply.
            host: Optional stage for a hosted compile. Launch leaves it absent.

        Returns:
            A world containing the locked bodies and the current catalog when requested.

        Raises:
            WorldUnavailable: The sources failed or changed on every attempt.
            WorldIncomplete: A locked body changed or the compiler kept requesting data.
        """
        return await self._read_consistent_world(document, tenant, viewer, lock, host, False)

    async def _read_catalog(
        self, tenant: TenantId, viewer: PrincipalId, refs: Sequence[Ref]
    ) -> CatalogSlice:
        return await _or_unavailable(
            "catalog",
            self.catalog.read(CatalogTenant(UUID(tenant)), CatalogViewer(UUID(viewer)), refs),
        )

    async def _snapshot_marker(self, tenant: TenantId, viewer: PrincipalId) -> WorldRead:
        catalog = await self._read_catalog(tenant, viewer, ())
        table = await _or_unavailable("provider_table", self.providers.read_cells(()))
        return WorldRead(RELEASE, catalog.generation, table.version)

    async def _read_consistent_world(
        self,
        document: bytes,
        tenant: TenantId,
        viewer: PrincipalId,
        lock: Lock | None,
        host: ResolvedStage | None,
        all_providers: bool,
    ) -> CompileWorld:
        reason = "changing"
        for _ in range(SNAPSHOT_ATTEMPTS):
            try:
                marker = await self._snapshot_marker(tenant, viewer)
                world = await self._start_world(tenant, viewer, marker, lock, host)
                world = await self._resolve_needs(document, world, host, all_providers)
                if await self._snapshot_marker(tenant, viewer) == marker:
                    if host is not None and lock is not None:
                        _check_locked_bodies(world, lock)
                    return world
                reason = "changing"
            except WorldUnavailable as error:
                reason = error.reason
        raise WorldUnavailable(reason)

    async def _start_world(
        self,
        tenant: TenantId,
        viewer: PrincipalId,
        marker: WorldRead,
        lock: Lock | None,
        host: ResolvedStage | None,
    ) -> CompileWorld:
        catalog = None if lock is not None else CatalogSlice(marker.catalog_generation, {}, {})
        current = None
        if lock is not None and host is None:
            current = await self._read_catalog(tenant, viewer, tuple(lock.entries))
            if current.generation != marker.catalog_generation:
                raise WorldUnavailable("changing")
        return CompileWorld(
            tenant=tenant,
            owner=viewer,
            release=RELEASE,
            catalog=catalog,
            lock=lock,
            current=current,
            items={},
            asked=frozenset(),
            provider_table=ProviderTableSlice(marker.provider_table_version, {}),
            lookups={},
            read_at=marker,
        )

    async def _resolve_needs(
        self, document: bytes, world: CompileWorld, host: ResolvedStage | None, all_providers: bool
    ) -> CompileWorld:
        names = (
            await _or_unavailable("provider_table", self.providers.list_providers())
            if all_providers
            else ()
        )
        for round_index in range(MAX_NEED_ROUNDS):
            missing = self._gather_needs(document, world, host, names)
            if not missing:
                return world
            if round_index == MAX_NEED_ROUNDS - 1:
                break
            world = await self._fetch(world, missing)
        raise WorldIncomplete("compiler still needs data after eight reads")

    def _gather_needs(
        self, document: bytes, world: CompileWorld, host: ResolvedStage | None, names: Sequence[str]
    ) -> list[WorldNeed]:
        missing = list(self.compiler.needs(document, world, host))
        if world.lock is not None:
            missing.extend(
                WorldNeed("catalog_item", entry.exact)
                for entry in world.lock.entries.values()
                if entry.exact not in world.asked
            )
        for name in names:
            if name not in world.provider_table.cells:
                missing.append(WorldNeed("provider", name))
            elif (
                cells := world.provider_table.cells[name]
            ) is not None and cells.provider not in world.asked:
                missing.append(WorldNeed("catalog_item", cells.provider))
        return missing

    async def _fetch(self, world: CompileWorld, needs: Sequence[WorldNeed]) -> CompileWorld:
        refs = tuple(dict.fromkeys(Ref(n.ref) for n in needs if n.kind == "catalog_item" and n.ref))
        providers = tuple(dict.fromkeys(n.ref for n in needs if n.kind == "provider" and n.ref))
        catalog, items = await self._fetch_items(world, refs)
        table = await self._fetch_provider_cells(world, providers)
        lookups = await self._fetch_lookups(world, needs)
        return replace(
            world,
            catalog=catalog,
            items=items,
            asked=world.asked.union(refs),
            provider_table=table,
            lookups=lookups,
        )

    async def _fetch_items(
        self, world: CompileWorld, refs: Sequence[Ref]
    ) -> tuple[CatalogSlice | None, dict[Hash, CatalogItem]]:
        items = dict(world.items)
        catalog = world.catalog
        if refs:
            found = await self._read_catalog(world.tenant, world.owner, refs)
            if found.generation != world.read_at.catalog_generation:
                raise WorldUnavailable("changing")
            items.update((item.hash, item) for item in found.items.values())
            if catalog is not None:
                catalog = CatalogSlice(
                    catalog.generation,
                    {**catalog.resolved, **found.resolved},
                    {**catalog.items, **found.items},
                )
        return catalog, items

    async def _fetch_provider_cells(
        self, world: CompileWorld, providers: Sequence[str]
    ) -> ProviderTableSlice:
        table = world.provider_table
        if providers:
            read = await _or_unavailable("provider_table", self.providers.read_cells(providers))
            if read.version != world.read_at.provider_table_version:
                raise WorldUnavailable("changing")
            table = ProviderTableSlice(
                table.version, {**table.cells, **read.cells}, {**table.subsets, **read.subsets}
            )
        return table

    async def _fetch_lookups(
        self, world: CompileWorld, needs: Sequence[WorldNeed]
    ) -> Mapping[str, Mapping[str, object | None]]:
        keys: dict[str, list[str]] = defaultdict(list)
        for need in needs:
            if need.kind == "lookup" and need.lookup is not None and need.key is not None:
                keys[need.lookup].append(need.key)
        lookups = dict(world.lookups)
        for check, wanted in keys.items():
            if check not in self.lookups:
                raise RuntimeError(f"no registered lookup for {check}")
            values = await _or_unavailable("lookup", self.lookups[check].read(world.tenant, wanted))
            lookups[check] = {**lookups.get(check, {}), **{key: values.get(key) for key in wanted}}
        return lookups


def _check_locked_bodies(world: CompileWorld, lock: Lock) -> None:
    for entry in lock.entries.values():
        body = world.items.get(entry.hash)
        if body is None or body.ref != entry.exact:
            raise WorldIncomplete(f"locked body changed: {entry.exact}")
