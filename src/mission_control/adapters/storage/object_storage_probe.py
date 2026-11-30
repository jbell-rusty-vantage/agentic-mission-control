"""The object storage check and the probe `object_storage` at build step 1 (01, 7.3 and 7.8).

A plain reachability call against the endpoint the settings of object storage name: a signed
`HeadBucket` of the custody bucket, answered within the probes' 2 seconds. 07's Blob custody takes
it over at build step 2, with `BlobCustody.reachable`. The settings are 07's:
`MC_OBJECT_STORAGE_URL`, `MC_OBJECT_STORAGE_REGION`, `MC_OBJECT_STORAGE_BUCKET` and
`MC_OBJECT_STORAGE_ACCESS_KEY_FILE`, a JSON file with `access_key_id` and `secret_access_key`.

The key file is read once, when the endpoint is built: a file that is missing or malformed is a
defect of the installation's configuration, refused when the process starts, and never counted as a
bucket that does not answer.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from aiobotocore.config import AioConfig
from aiobotocore.session import get_session

KEY_FILE = "MC_OBJECT_STORAGE_ACCESS_KEY_FILE"


@dataclass(frozen=True)
class ObjectStorageEndpoint:
    url: str
    region: str
    bucket: str
    access_key_id: str = field(repr=False)
    secret_access_key: str = field(repr=False)

    @classmethod
    def from_settings(cls, values: Mapping[str, str]) -> ObjectStorageEndpoint:
        """The endpoint the four settings name. Raises `OSError` for a key file that cannot be
        read, `ValueError` for one that is not a JSON object with the two keys."""
        key = json.loads(Path(values[KEY_FILE]).read_text(encoding="utf-8"))
        if not isinstance(key, dict) or not all(
            isinstance(key.get(name), str) and key[name]
            for name in ("access_key_id", "secret_access_key")
        ):
            raise ValueError(f"{values[KEY_FILE]}: not an object with the two keys")
        return cls(
            url=values["MC_OBJECT_STORAGE_URL"],
            region=values["MC_OBJECT_STORAGE_REGION"],
            bucket=values["MC_OBJECT_STORAGE_BUCKET"],
            access_key_id=key["access_key_id"],
            secret_access_key=key["secret_access_key"],
        )


class ObjectStorageProbe:
    """Whether the custody bucket answers."""

    def __init__(self, endpoint: ObjectStorageEndpoint, seconds: float) -> None:
        self.endpoint = endpoint
        self.seconds = seconds
        self._stack = AsyncExitStack()
        self._client: Any = None

    async def _open(self) -> Any:
        """The S3 client, made once: making it reads botocore's model, which is not the answer
        the probe times."""
        if self._client is None:
            config = AioConfig(
                signature_version="s3v4",
                s3={"addressing_style": "path"},
                connect_timeout=self.seconds,
                read_timeout=self.seconds,
                retries={"max_attempts": 1},
            )
            self._client = await self._stack.enter_async_context(
                get_session().create_client(
                    "s3",
                    endpoint_url=self.endpoint.url,
                    region_name=self.endpoint.region,
                    aws_access_key_id=self.endpoint.access_key_id,
                    aws_secret_access_key=self.endpoint.secret_access_key,
                    config=config,
                )
            )
        return self._client

    async def reachable(self) -> bool:
        """True when the custody bucket answered within the probe's time; it never raises."""
        try:
            client = await self._open()
            async with asyncio.timeout(self.seconds):
                await client.head_bucket(Bucket=self.endpoint.bucket)
        except Exception:  # a probe that raises or times out counts as false (01, 7.3)
            return False
        return True

    async def close(self) -> None:
        await self._stack.aclose()
        self._client = None
