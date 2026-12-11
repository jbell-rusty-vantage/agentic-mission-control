"""WorldReader supplies consistent snapshots for draft and locked compilation."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Literal, Protocol

from mission_control.domain.engine.compiler.compile_types import (
    CatalogSlice,
    CompileWorld,
    Lock,
    ProviderTableSlice,
)
from mission_control.domain.engine.compiler.compile_types import PrincipalId as WorldOwner
from mission_control.domain.engine.compiler.compile_types import TenantId as WorldTenant
from mission_control.domain.engine.compiler.manifest_types import Ref
from mission_control.domain.surface.edge_types import PrincipalId, TenantId


class WorldPort(Protocol):
    """Read the items and providers needed to compile one manifest."""

    async def for_draft(
        self,
        document: bytes,
        tenant: TenantId,
        viewer: PrincipalId,
        providers: Literal["named", "all"] = "named",
    ) -> CompileWorld: ...

    async def for_lock(
        self, document: bytes, lock: Lock, tenant: WorldTenant, viewer: WorldOwner
    ) -> CompileWorld: ...


class CatalogReads(Protocol):
    """Read the catalog refs visible to a viewer in one tenant."""

    async def read(
        self, tenant: TenantId, viewer: PrincipalId, refs: Sequence[Ref]
    ) -> CatalogSlice: ...


class ProviderTableReads(Protocol):
    """Read provider names and the cells at one table version."""

    async def read_cells(self, providers: Sequence[str]) -> ProviderTableSlice: ...
    async def list_providers(self) -> Sequence[str]: ...


class Lookup(Protocol):
    """Read the requested keys for one registered compiler check."""

    async def read(self, tenant: WorldTenant, keys: Sequence[str]) -> Mapping[str, object]: ...
