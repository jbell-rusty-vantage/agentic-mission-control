"""Defect: an aiohttp payload error raised after GetObject returns its headers escapes as
something other than StoreUnavailable."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest

from mission_control.adapters.storage import s3_blob_store
from mission_control.adapters.storage.s3_blob_store import ObjectStorageEndpoint, S3BlobStore
from mission_control.application.ports.faults import StoreUnavailable


@asynccontextmanager
async def _endpoint(bodies: list[bytes]) -> AsyncIterator[S3BlobStore]:
    """Each signed GetObject has a three-byte Content-Length, including truncated replies."""

    async def respond(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            await reader.readuntil(b"\r\n\r\n")
            writer.write(
                b"HTTP/1.1 200 OK\r\nContent-Length: 3\r\nConnection: close\r\n\r\n" + bodies.pop(0)
            )
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    async with await asyncio.start_server(respond, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        store = S3BlobStore(
            ObjectStorageEndpoint(
                f"http://127.0.0.1:{port}", "us-east-1", "proof", "local", "local"
            )
        )
        try:
            yield store
        finally:
            await store.close()


@pytest.mark.parametrize("last", [b"abc", b"a"])
async def test_truncated_get_retries_even_with_an_unrelated_profile(
    last: bytes,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AWS_PROFILE", "unrelated-profile-that-does-not-exist")
    monkeypatch.setattr(s3_blob_store, "WAITS", (0, 0))
    bodies = [b"a", b"ab", last]
    async with _endpoint(bodies) as store:
        if last == b"abc":
            assert await store.get_object("example") == last
        else:
            with pytest.raises(StoreUnavailable) as fault:
                await store.get_object("example")
            assert fault.value.reason == "object_storage"
    assert not bodies
