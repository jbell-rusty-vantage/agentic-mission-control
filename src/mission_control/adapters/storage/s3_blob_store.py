"""Custody bucket client, including the retry and multipart boundaries of 07 §15.1."""

from __future__ import annotations

import asyncio
import io
import logging
import math
import os
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any

import aioboto3
from aiobotocore.config import AioConfig
from aiobotocore.session import AioSession
from aiohttp import ClientPayloadError
from botocore.exceptions import (
    BotoCoreError,
    ClientError,
    ConnectionClosedError,
    ConnectTimeoutError,
    EndpointConnectionError,
    IncompleteReadError,
    ReadTimeoutError,
    ResponseStreamingError,
)

from mission_control.application.ports.faults import StoreUnavailable

if TYPE_CHECKING:
    from mission_control.bootstrap.settings import Settings

LOG = logging.getLogger(__name__)
MIB = 1 << 20
MULTIPART_THRESHOLD = 16 * MIB
WAITS = (1, 4)
TRANSPORT_ERRORS = (
    ClientPayloadError,
    ConnectionClosedError,
    ConnectTimeoutError,
    EndpointConnectionError,
    IncompleteReadError,
    ReadTimeoutError,
    ResponseStreamingError,
    OSError,
)
THROTTLED = {"SlowDown", "Throttling", "ThrottlingException", "TooManyRequestsException"}


@dataclass(frozen=True)
class ObjectStorageEndpoint:
    url: str
    region: str
    bucket: str
    access_key_id: str = field(repr=False)
    secret_access_key: str = field(repr=False)


def _retryable(error: Exception) -> bool:
    if isinstance(error, ClientError):
        status = error.response.get("ResponseMetadata", {}).get("HTTPStatusCode", 0)
        code = error.response.get("Error", {}).get("Code")
        return status >= 500 or status == 429 or code in THROTTLED
    return isinstance(error, TRANSPORT_ERRORS)


class S3BlobStore:
    def __init__(self, endpoint: ObjectStorageEndpoint) -> None:
        self.endpoint = endpoint
        self._stack = AsyncExitStack()
        self._open_lock = asyncio.Lock()
        self._client: Any = None

    async def _open(self) -> Any:
        async with self._open_lock:
            if self._client is None:
                # This installation supplies both keys and its endpoint; an operator's unrelated
                # AWS_PROFILE must not redirect or prevent construction of the custody client.
                sdk = AioSession(session_vars={"profile": (None, [], None, None)})
                session = aioboto3.Session(botocore_session=sdk)
                client = session.client(
                    "s3",
                    endpoint_url=self.endpoint.url,
                    region_name=self.endpoint.region,
                    aws_access_key_id=self.endpoint.access_key_id,
                    aws_secret_access_key=self.endpoint.secret_access_key,
                    config=AioConfig(
                        signature_version="s3v4",
                        s3={"addressing_style": "path"},
                        request_checksum_calculation="when_required",
                        response_checksum_validation="when_required",
                        retries={"total_max_attempts": 1},
                        connect_timeout=5,
                        read_timeout=30,
                    ),
                )
                self._client = await self._stack.enter_async_context(client)
        return self._client

    async def close(self) -> None:
        await self._stack.aclose()
        self._client = None

    async def head_bucket(self) -> bool:
        start = time.monotonic()
        try:
            async with asyncio.timeout(2):
                client = await self._open()
                await client.head_bucket(Bucket=self.endpoint.bucket)
        except Exception as error:
            self._log_failure("HeadBucket", 1, error, start)
            return False
        return True

    @staticmethod
    def _log_failure(name: str, attempt: int, error: Exception, start: float) -> None:
        code = (
            error.response.get("Error", {}).get("Code") if isinstance(error, ClientError) else None
        )
        LOG.warning(
            "S3 %s try=%d fault=%s response=%s ms=%d",
            name,
            attempt,
            type(error).__name__,
            code,
            (time.monotonic() - start) * 1000,
        )

    async def _try[T](self, name: str, call: Callable[[], Awaitable[T]]) -> T:
        for attempt in range(1, len(WAITS) + 2):
            start = time.monotonic()
            try:
                return await call()
            except (BotoCoreError, ClientError, ClientPayloadError, OSError) as error:
                self._log_failure(name, attempt, error, start)
                if attempt > len(WAITS) or not _retryable(error):
                    raise StoreUnavailable("object_storage") from error
                await asyncio.sleep(WAITS[attempt - 1])
        raise AssertionError("unreachable")

    async def get_object(self, key: str) -> bytes | None:
        client = await self._open()

        async def get() -> bytes | None:
            try:
                response = await client.get_object(Bucket=self.endpoint.bucket, Key=key)
            except client.exceptions.NoSuchKey:
                return None
            body = response["Body"]
            async with body:
                return await body.read()

        return await self._try("GetObject", get)

    async def put_object(self, key: str, data: bytes | Path, size: int, media_type: str) -> None:
        client = await self._open()
        target = {"Bucket": self.endpoint.bucket, "Key": key}
        if size <= MULTIPART_THRESHOLD:
            payload = data if isinstance(data, bytes) else await asyncio.to_thread(data.read_bytes)
            await self._try(
                "PutObject",
                lambda: client.put_object(
                    **target,
                    Body=payload,
                    ContentLength=size,
                    ContentType=media_type,
                ),
            )
            return
        upload = await self._try(
            "CreateMultipartUpload",
            lambda: client.create_multipart_upload(
                **target,
                ContentType=media_type,
            ),
        )
        target["UploadId"] = upload["UploadId"]
        parts: list[dict[str, str | int]] = []
        part_size = max(MULTIPART_THRESHOLD, math.ceil(size / (10_000 * MIB)) * MIB)
        try:
            with io.BytesIO(data) if isinstance(data, bytes) else data.open("rb") as stream:
                while part := await asyncio.to_thread(stream.read, part_size):
                    number = len(parts) + 1
                    result = await self._try(
                        "UploadPart",
                        partial(
                            client.upload_part,
                            **target,
                            PartNumber=number,
                            Body=part,
                        ),
                    )
                    parts.append({"PartNumber": number, "ETag": result["ETag"]})
            await self._try(
                "CompleteMultipartUpload",
                lambda: client.complete_multipart_upload(
                    **target,
                    MultipartUpload={"Parts": parts},
                ),
            )
        except BaseException:
            try:
                await self._try(
                    "AbortMultipartUpload", lambda: client.abort_multipart_upload(**target)
                )
            except StoreUnavailable:
                LOG.error("S3 abort failed key=%s upload=%s", key, target["UploadId"])
            raise
        LOG.info("S3 multipart completed parts=%d", len(parts))


# Two step-4 payload stores still use the pre-custody client settings (07 §17.4).
def s3_region(settings: Settings) -> str:
    """The S3 signing region: ``S3_REGION``, else ``AWS_REGION``."""
    return settings.s3_region or settings.aws_region


def create_aws_session(settings: Settings) -> aioboto3.Session:
    """Use the normal AWS credential chain, including the user's authenticated CLI profile.

    Explicit S3 keys (``S3_ACCESS_KEY_ID`` / ``S3_SECRET_ACCESS_KEY``, an S3-compatible store
    such as Supabase Storage) take precedence over the profile and the chain.
    """
    kwargs: dict[str, Any] = {"region_name": s3_region(settings)}
    key_id, secret = settings.s3_access_key_id, settings.s3_secret_access_key
    explicit = key_id is not None and secret is not None
    if key_id is not None and secret is not None:
        # No profile is selected or required: the keys sign every request.
        kwargs["aws_access_key_id"] = key_id.get_secret_value()
        kwargs["aws_secret_access_key"] = secret.get_secret_value()
    if settings.aws_profile and not explicit:
        kwargs["profile_name"] = settings.aws_profile
    else:
        # A blank AWS_PROFILE is an explicit (invalid) profile to botocore.
        # Ignore only empty profile variables in this session, preserving the
        # SDK's precedence and all other credential providers without changing
        # the process environment.
        config_name, env_names, default, conversion = AioSession.SESSION_VARIABLES["profile"]
        names = [env_names] if isinstance(env_names, str) else (env_names or [])
        profile_env = [name for name in names if os.environ.get(name) != ""]
        kwargs["botocore_session"] = AioSession(
            session_vars={"profile": (config_name, profile_env, default, conversion)}
        )
    return aioboto3.Session(**kwargs)


def s3_client_config(settings: Settings) -> AioConfig:
    """SigV4; path-style when the endpoint needs it. Checksums only when an operation requires
    them: botocore 1.36+ sends CRC32 trailers by default, which S3-compatible stores (Supabase
    Storage) reject or do not return."""
    return AioConfig(
        signature_version="s3v4",
        s3={"addressing_style": "path"} if settings.s3_force_path_style else None,
        request_checksum_calculation="when_required",
        response_checksum_validation="when_required",
    )


@asynccontextmanager
async def s3_client(settings: Settings) -> AsyncIterator[Any]:
    """Yield an async S3 client and always close its underlying HTTP session.

    The single choke point for every S3 call: the endpoint (``S3_ENDPOINT_URL``, unset for AWS),
    the signing region and the client configuration all apply here.
    """
    session = create_aws_session(settings)
    async with session.client(
        "s3",
        endpoint_url=settings.s3_endpoint_url,
        region_name=s3_region(settings),
        config=s3_client_config(settings),
    ) as client:
        yield client
