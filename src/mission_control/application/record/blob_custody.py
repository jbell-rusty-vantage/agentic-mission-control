"""Content-addressed Blob custody (07 §7.4, A3 and A4)."""

from __future__ import annotations

import asyncio
import hashlib
import re
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from mission_control.application.ports.blob_custody_port import (
    BlobCustodyPort,
    BlobRows,
    BlobScope,
    TenantApplications,
)
from mission_control.domain.engine.canonical_json import Hash, hash_bytes
from mission_control.domain.surface.edge_types import TenantId

PUT_LIMIT = 1_073_741_824
MEDIA_TYPE = re.compile(r"[a-z0-9][a-z0-9!#$&^_.+-]*/[a-z0-9][a-z0-9!#$&^_.+-]*(;.*)?")
HASH = re.compile(r"sha256:[0-9a-f]{64}")


class RecordError(ValueError):
    """Caller supplied an invalid hash or media type (07 §7.1)."""

    def __init__(self, code: str, detail: dict[str, str]) -> None:
        self.code, self.detail = code, detail
        super().__init__(code)


class BlobTooLarge(Exception):
    def __init__(self, size: int, limit: int) -> None:
        self.size, self.limit = size, limit
        super().__init__(size, limit)


class BlobLost(Exception):
    def __init__(self, digest: str, state: str) -> None:
        self.hash, self.state = digest, state
        super().__init__(digest, state)


@asynccontextmanager
async def _source(
    data: bytes | AsyncIterator[bytes],
) -> AsyncIterator[tuple[bytes | Path, int, Hash]]:
    if isinstance(data, bytes):
        if len(data) > PUT_LIMIT:
            raise BlobTooLarge(len(data), PUT_LIMIT)
        yield data, len(data), hash_bytes(data)
        return

    digest = hashlib.sha256()
    size = 0
    with tempfile.NamedTemporaryFile(delete_on_close=False) as spool:
        async for chunk in data:
            size += len(chunk)
            if size > PUT_LIMIT:
                raise BlobTooLarge(size, PUT_LIMIT)
            digest.update(chunk)
            await asyncio.to_thread(spool.write, chunk)
        spool.close()
        yield Path(spool.name), size, Hash("sha256:" + digest.hexdigest())


def _key(scope: BlobScope, digest: str) -> str:
    digits = digest.removeprefix("sha256:")
    return f"{scope.application}/{scope.tenant}/sha256/{digits[:2]}/{digits}"


class BlobCustody:
    def __init__(self, store: BlobCustodyPort, rows: BlobRows, tenants: TenantApplications) -> None:
        self.store = store
        self.rows = rows
        self.tenants = tenants

    async def put(
        self,
        tenant: TenantId,
        data: bytes | AsyncIterator[bytes],
        media_type: str,
        *,
        data_class: str | None = None,
        outside: bool = False,
    ) -> Hash:
        media_type = media_type.lower()
        if len(media_type) > 255 or not MEDIA_TYPE.fullmatch(media_type):
            raise RecordError("BLOB_INVALID", {"media_type": media_type})
        async with _source(data) as (source, size, digest):
            scope = BlobScope(tenant, await self.tenants.application_of(tenant))
            row = await self.rows.state(scope, digest)
            if row is None or row.state != "present":
                await self.store.put_object(_key(scope, digest), source, size, media_type)
            elif not (
                (outside and not row.outside) or (data_class is not None and row.data_class is None)
            ):
                return digest
            await self.rows.record(scope, digest, size, media_type, data_class, outside)
            return digest

    async def get(self, tenant: TenantId, digest: str) -> bytes:
        if not HASH.fullmatch(digest):
            raise RecordError("BLOB_INVALID", {"hash": digest})
        scope = BlobScope(tenant, await self.tenants.application_of(tenant))
        row = await self.rows.state(scope, digest)
        if row is None or row.state != "present":
            raise BlobLost(digest, "absent" if row is None else row.state)
        data = await self.store.get_object(_key(scope, digest))
        if data is None or hash_bytes(data) != digest:
            raise BlobLost(digest, await self.rows.mark_lost(scope, digest) or "absent")
        return data

    async def reachable(self) -> bool:
        return await self.store.head_bucket()
