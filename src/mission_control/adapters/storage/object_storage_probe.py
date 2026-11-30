"""The object storage check and the probe `object_storage` at build step 1 (01, 7.3 and 7.8).

A plain reachability call against the endpoint the settings of object storage name: a signed
`HeadBucket` of the custody bucket, answered within 2 seconds. 07's Blob custody takes it over at
build step 2, with `BlobCustody.reachable`. The settings are 07's: `MC_OBJECT_STORAGE_URL`,
`MC_OBJECT_STORAGE_REGION`, `MC_OBJECT_STORAGE_BUCKET` and
`MC_OBJECT_STORAGE_ACCESS_KEY_FILE`, a JSON file with `access_key_id` and `secret_access_key`.
"""

from __future__ import annotations

import asyncio
import json
from contextlib import AsyncExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from aiobotocore.config import AioConfig
from aiobotocore.session import get_session

# A probe answers within 2 seconds or counts as false (01, 7.3; a starting value).
PROBE_SECONDS = 2.0


@dataclass(frozen=True)
class ObjectStorageEndpoint:
    url: str
    region: str
    bucket: str
    access_key_file: Path


class ObjectStorageProbe:
    """Whether the custody bucket answers."""

    def __init__(self, endpoint: ObjectStorageEndpoint) -> None:
        self.endpoint = endpoint
        self._stack = AsyncExitStack()
        self._client: Any = None

    async def _open(self) -> Any:
        """The S3 client, made once: making it reads botocore's model, which is not the answer
        the probe times."""
        if self._client is None:
            key = json.loads(self.endpoint.access_key_file.read_text(encoding="utf-8"))
            config = AioConfig(
                signature_version="s3v4",
                s3={"addressing_style": "path"},
                connect_timeout=PROBE_SECONDS,
                read_timeout=PROBE_SECONDS,
                retries={"max_attempts": 1},
            )
            self._client = await self._stack.enter_async_context(
                get_session().create_client(
                    "s3",
                    endpoint_url=self.endpoint.url,
                    region_name=self.endpoint.region,
                    aws_access_key_id=key["access_key_id"],
                    aws_secret_access_key=key["secret_access_key"],
                    config=config,
                )
            )
        return self._client

    async def reachable(self) -> bool:
        """True when the custody bucket answered within 2 seconds; it never raises."""
        try:
            client = await self._open()
            async with asyncio.timeout(PROBE_SECONDS):
                await client.head_bucket(Bucket=self.endpoint.bucket)
        except Exception:  # a probe that raises or times out counts as false (01, 7.3)
            return False
        return True

    async def close(self) -> None:
        await self._stack.aclose()
        self._client = None
