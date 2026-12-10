"""WorldReader supplies consistent snapshots for draft and locked compilation."""

from __future__ import annotations

from typing import Literal, Protocol

from mission_control.domain.engine.compiler.compile_types import (
    CompileWorld,
    Lock,
)
from mission_control.domain.engine.compiler.compile_types import PrincipalId as WorldOwner
from mission_control.domain.engine.compiler.compile_types import TenantId as WorldTenant
from mission_control.domain.surface.edge_types import PrincipalId, TenantId


class WorldPort(Protocol):
    """Read the items and providers needed to compile one manifest."""

    async def for_draft(
        self,
        document: bytes,
        tenant: TenantId,
        owner: PrincipalId,
        providers: Literal["named", "all"] = "named",
    ) -> CompileWorld: ...

    async def for_lock(
        self, document: bytes, lock: Lock, tenant: WorldTenant, owner: WorldOwner
    ) -> CompileWorld: ...
