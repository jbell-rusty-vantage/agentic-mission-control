"""Ports of Blob custody (07 §7.4). Each row operation runs its own scoped transaction."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from mission_control.domain.surface.edge_types import TenantId


@dataclass(frozen=True)
class BlobRow:
    state: str
    size: int
    media_type: str
    data_class: str | None
    outside: bool


@dataclass(frozen=True)
class BlobScope:
    tenant: TenantId
    application: str


class BlobCustodyPort(Protocol):
    async def put_object(
        self, key: str, data: bytes | Path, size: int, media_type: str
    ) -> None: ...
    async def get_object(self, key: str) -> bytes | None: ...
    async def head_bucket(self) -> bool: ...


class BlobRows(Protocol):
    async def state(self, scope: BlobScope, digest: str) -> BlobRow | None: ...
    async def record(
        self,
        scope: BlobScope,
        digest: str,
        size: int,
        media_type: str,
        data_class: str | None,
        outside: bool,
    ) -> str | None: ...
    async def mark_lost(self, scope: BlobScope, digest: str) -> str | None: ...


class TenantApplications(Protocol):
    async def application_of(self, tenant: TenantId) -> str: ...
