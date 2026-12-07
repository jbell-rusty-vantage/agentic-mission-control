"""Read a compiler world at one catalog generation and provider table version (03, A9)."""

from collections import defaultdict
from collections.abc import Awaitable, Mapping, Sequence
from dataclasses import replace
from typing import Literal, Protocol
from uuid import UUID

from mission_control.domain.engine.compiler.compile_types import (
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
from mission_control.domain.surface.edge_types import PrincipalId as CatalogOwner
from mission_control.domain.surface.edge_types import TenantId as CatalogTenant
from mission_control.release import RELEASE


class CatalogReads(Protocol):
    async def read_items(
        self, tenant: CatalogTenant, owner: CatalogOwner, refs: Sequence[Ref]
    ) -> CatalogSlice: ...


class ProviderTableReads(Protocol):
    async def read_cells(self, providers: Sequence[str]) -> ProviderTableSlice: ...
    async def list_providers(self) -> Sequence[str]: ...


class Lookup(Protocol):
    async def read(self, tenant: TenantId, keys: Sequence[str]) -> Mapping[str, object]: ...


class WorldUnavailable(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class WorldIncomplete(RuntimeError):
    """The compiler is still asking for names after eight reads."""


async def _read[T](source: str, result: Awaitable[T]) -> T:
    try:
        return await result
    except Exception as error:
        raise WorldUnavailable(source) from error


class WorldReader:
    def __init__(self, compiler: Compiler, catalog: CatalogReads, providers: ProviderTableReads):
        self.compiler = compiler
        self.catalog = catalog
        self.providers = providers
        self.lookups: dict[str, Lookup] = {}

    def register_lookup(self, check: str, lookup: Lookup) -> None:
        if check in self.lookups:
            raise ValueError(f"lookup registered twice for {check}")
        self.lookups[check] = lookup

    async def for_draft(
        self,
        document: bytes,
        tenant: UUID | str,
        owner: UUID | str,
        providers: Literal["named", "all"] = "named",
    ) -> CompileWorld:
        return await self._world(
            document, TenantId(str(tenant)), PrincipalId(str(owner)), None, None, providers == "all"
        )

    async def for_lock(
        self,
        document: bytes,
        lock: Lock,
        tenant: TenantId,
        owner: PrincipalId,
        host: ResolvedStage | None = None,
    ) -> CompileWorld:
        return await self._world(document, tenant, owner, lock, host, False)

    async def _catalog(
        self, tenant: TenantId, owner: PrincipalId, refs: Sequence[Ref]
    ) -> CatalogSlice:
        return await _read(
            "catalog",
            self.catalog.read_items(CatalogTenant(UUID(tenant)), CatalogOwner(UUID(owner)), refs),
        )

    async def _head(self, tenant: TenantId, owner: PrincipalId) -> WorldRead:
        catalog = await self._catalog(tenant, owner, ())
        table = await _read("provider_table", self.providers.read_cells(()))
        return WorldRead(RELEASE, catalog.generation, table.version)

    async def _world(
        self,
        document: bytes,
        tenant: TenantId,
        owner: PrincipalId,
        lock: Lock | None,
        host: ResolvedStage | None,
        all_providers: bool,
    ) -> CompileWorld:
        reason = "changing"
        for _ in range(3):
            try:
                head = await self._head(tenant, owner)
                catalog = (
                    None if lock is not None else CatalogSlice(head.catalog_generation, {}, {})
                )
                current = None
                if lock is not None and host is None:
                    current = await self._catalog(tenant, owner, tuple(lock.entries))
                    if current.generation != head.catalog_generation:
                        raise WorldUnavailable("changing")
                world = CompileWorld(
                    tenant,
                    owner,
                    RELEASE,
                    catalog,
                    lock,
                    current,
                    {},
                    frozenset(),
                    ProviderTableSlice(head.provider_table_version, {}),
                    {},
                    head,
                )
                names = (
                    await _read("provider_table", self.providers.list_providers())
                    if all_providers
                    else ()
                )
                for round_index in range(9):
                    missing = list(self.compiler.needs(document, world, host))
                    if lock is not None:
                        missing.extend(
                            WorldNeed("catalog_item", entry.exact)
                            for entry in lock.entries.values()
                            if entry.exact not in world.asked
                        )
                    for name in names:
                        if name not in world.provider_table.cells:
                            missing.append(WorldNeed("provider", name))
                        elif (
                            cells := world.provider_table.cells[name]
                        ) is not None and cells.provider not in world.asked:
                            missing.append(WorldNeed("catalog_item", cells.provider))
                    if not missing:
                        break
                    if round_index == 8:
                        raise WorldIncomplete("compiler still needs data after eight reads")
                    world = await self._fill(world, missing)
                if await self._head(tenant, owner) == head:
                    if host is not None and lock is not None:
                        for entry in lock.entries.values():
                            body = world.items.get(entry.hash)
                            if body is None or body.ref != entry.exact:
                                raise WorldIncomplete(f"locked body changed: {entry.exact}")
                    return world
                reason = "changing"
            except WorldUnavailable as error:
                reason = error.reason
        raise WorldUnavailable(reason)

    async def _fill(self, world: CompileWorld, needs: Sequence[WorldNeed]) -> CompileWorld:
        refs = tuple(dict.fromkeys(Ref(n.ref) for n in needs if n.kind == "catalog_item" and n.ref))
        providers = tuple(dict.fromkeys(n.ref for n in needs if n.kind == "provider" and n.ref))
        items = dict(world.items)
        catalog = world.catalog
        if refs:
            found = await self._catalog(world.tenant, world.owner, refs)
            if found.generation != world.read_at.catalog_generation:
                raise WorldUnavailable("changing")
            items.update((item.hash, item) for item in found.items.values())
            if catalog is not None:
                catalog = CatalogSlice(
                    catalog.generation,
                    {**catalog.resolved, **found.resolved},
                    {**catalog.items, **found.items},
                )
        table = world.provider_table
        if providers:
            read = await _read("provider_table", self.providers.read_cells(providers))
            if read.version != world.read_at.provider_table_version:
                raise WorldUnavailable("changing")
            table = ProviderTableSlice(
                table.version, {**table.cells, **read.cells}, {**table.subsets, **read.subsets}
            )
        keys: dict[str, list[str]] = defaultdict(list)
        for need in needs:
            if need.kind == "lookup" and need.lookup is not None and need.key is not None:
                keys[need.lookup].append(need.key)
        lookups = dict(world.lookups)
        for check, wanted in keys.items():
            if check not in self.lookups:
                raise RuntimeError(f"no registered lookup for {check}")
            values = await _read("lookup", self.lookups[check].read(world.tenant, wanted))
            lookups[check] = {**lookups.get(check, {}), **{key: values.get(key) for key in wanted}}
        return replace(
            world,
            catalog=catalog,
            items=items,
            asked=world.asked.union(refs),
            provider_table=table,
            lookups=lookups,
        )
