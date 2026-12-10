"""Ports of Blob custody (07 §7.4). Each row operation runs its own scoped transaction."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from mission_control.domain.engine.canonical_json import Hash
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


class BlobTooLarge(Exception):
    def __init__(self, size: int, limit: int) -> None:
        self.size, self.limit = size, limit
        super().__init__(size, limit)


class BlobLost(Exception):
    def __init__(self, digest: str, state: str) -> None:
        self.hash, self.state = digest, state
        super().__init__(digest, state)


class BlobStore(Protocol):
    """Store and retrieve content by hash on behalf of a tenant."""

    async def put(self, tenant: TenantId, data: bytes, media_type: str) -> Hash: ...
    async def get(self, tenant: TenantId, digest: str) -> bytes: ...


class BlobBytes(BlobStore, Protocol):
    """The two byte operations a provider receives from Blob custody."""
