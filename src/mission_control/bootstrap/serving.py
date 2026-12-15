"""Start each process and serve requests after its startup checks pass.

1. Check the settings the process reads.
2. Build the process's services using those settings.
3. Listen with health at 503 while checking the database and process dependencies.
4. Set health to 200 and serve requests once the checks pass.
5. On a startup refusal, write one JSON envelope to stderr and exit with status 1.

The five process entry points use this lifecycle. The installer shares its refusal
reporting. The server uses uvicorn and the checks in application.edge.startup.

Spec: 01 §7.8, §9.5.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import sys
from collections.abc import Awaitable, Callable, Coroutine
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import UUID

import uvicorn
from starlette.types import ASGIApp

from mission_control.adapters.postgres.scope import AsyncpgLoginPool
from mission_control.adapters.postgres.wrappers import functions
from mission_control.application.edge.edge_codes import fault_refusal, log_event, request_invalid
from mission_control.application.edge.request_parse import mint_request_id
from mission_control.application.edge.startup import (
    STARTUP_LOG,
    NamedCheck,
    object_storage_check,
    refusal_line,
    settings_refusals,
    startup_checks,
)
from mission_control.bootstrap.process_settings import ProcessSettings, read_settings
from mission_control.domain.surface.edge_types import ProcessName, Refusal
from mission_control.interfaces.http.health import Health, ready_gate
from mission_control.release import CONTRACT_BELOW, CONTRACT_MIN

if TYPE_CHECKING:
    from mission_control.application.record.blob_custody import BlobCustody

Startup = Callable[[str], Awaitable[tuple[Refusal, ...]]]
Background = Callable[[], Coroutine[Any, Any, None]]


class RefusedToStart(Exception):
    """Refusals found before a process serves, or before the installer writes: printed as one
    envelope on standard error, under `request_id` when a fault was logged with it, and the exit
    is 1."""

    def __init__(self, *refusals: Refusal, request_id: str | None = None) -> None:
        super().__init__(refusals[0].why)
        self.refusals = refusals
        self.request_id = request_id

    @classmethod
    def unreadable_file(
        cls, process: str, path: str | Path, error: BaseException
    ) -> RefusedToStart:
        """Report a required file that could not be read.

        Args:
            process: Name reported in the refusal.
            path: File that the process needs.
            error: Cause recorded under the refusal's request ID.

        Returns:
            A document_unreadable refusal that identifies the file.
        """
        request_id = mint_request_id()
        log_event(
            "start_refused",
            level=logging.ERROR,
            logger=STARTUP_LOG,
            request_id=request_id,
            process=process,
            file=str(path),
            fault=type(error).__name__,
            detail=str(error),
        )
        refusal = request_invalid(process, "document_unreadable", path=str(path))
        return cls(refusal, request_id=request_id)

    @classmethod
    def from_defect(cls, process: str, error: Exception) -> RefusedToStart:
        """Log an unexpected startup error and return its INTERNAL_ERROR refusal.

        Args:
            process: Name reported in the refusal.
            error: Fault to log under the refusal's request ID.
        """
        request_id = mint_request_id()
        return cls(fault_refusal(request_id, process, error), request_id=request_id)


def make_startup_checks(
    process: ProcessName,
    pools: tuple[AsyncpgLoginPool, ...],
    checks: tuple[NamedCheck, ...] = (),
    *,
    read_version: Callable[[AsyncpgLoginPool], Awaitable[Any]] = functions.contract_version,
) -> Startup:
    """Build the callable that checks database contracts and process dependencies in order.

    Args:
        process: Name used in refusals.
        pools: Database logins in startup order.
        checks: Steps to run after checking the contract range.
        read_version: Read the contract version for one pool.

    Returns:
        An asynchronous check accepting the request ID for this startup.
    """

    async def startup(request_id: str) -> tuple[Refusal, ...]:
        """Check every dependency for this startup request."""
        return await startup_checks(
            process,
            pools,
            checks,
            read_version=read_version,
            minimum=CONTRACT_MIN,
            below=CONTRACT_BELOW,
            request_id=request_id,
        )

    return startup


def build_object_storage(
    process: ProcessName,
    settings: ProcessSettings,
    pool: AsyncpgLoginPool,
) -> tuple[BlobCustody, NamedCheck, Callable[[], Awaitable[None]]]:
    """Build custody with this process's DB login and the bucket credential from its key file."""
    # Load the storage adapters only when this process builds custody.
    from mission_control.adapters.postgres.postgres_blob_custody import PostgresBlobCustody
    from mission_control.adapters.storage.s3_blob_store import ObjectStorageEndpoint, S3BlobStore
    from mission_control.application.record.blob_custody import BlobCustody

    setting = "MC_OBJECT_STORAGE_ACCESS_KEY_FILE"
    path = settings.path(setting)
    try:
        if not path.is_absolute():
            raise ValueError("relative path")
        with path.open(encoding="utf-8") as stream:
            if os.name == "posix" and os.fstat(stream.fileno()).st_mode & 0o077:
                raise ValueError("key file permissions")
            key = json.load(stream)
        if not isinstance(key, dict) or set(key) != {"access_key_id", "secret_access_key"}:
            raise ValueError("key file fields")
        if not all(isinstance(value, str) and value for value in key.values()):
            raise ValueError("empty or malformed credential")
    except (OSError, ValueError):
        raise RefusedToStart(
            request_invalid(
                process, "wrong_type", field=setting, expected="a private access key file"
            )
        ) from None
    endpoint = ObjectStorageEndpoint(
        settings.text("MC_OBJECT_STORAGE_URL"),
        settings.text("MC_OBJECT_STORAGE_REGION"),
        settings.text("MC_OBJECT_STORAGE_BUCKET"),
        key["access_key_id"],
        key["secret_access_key"],
    )
    store = S3BlobStore(endpoint)
    rows = PostgresBlobCustody(pool)
    custody = BlobCustody(store, rows, rows)
    return (
        custody,
        object_storage_check(process, custody.reachable, endpoint.bucket, endpoint.url),
        store.close,
    )


def write_refusals(refusals: tuple[Refusal, ...], request_id: str | None = None) -> None:
    """Write one refusal envelope and flush it before the process exits."""
    sys.stderr.write(refusal_line(refusals, request_id) + "\n")
    sys.stderr.flush()


def configure_log() -> None:
    """The process's log: one line for each record on standard error, a JSON line as it was
    written (the verifier's `credential_refused`, the faults with their request ids)."""
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stderr, force=True)


def split_bind(bind: str) -> tuple[str, int]:
    """`host:port`, as the settings of 7.8 hold it; step 0 of the start-up checks has held it."""
    host, _, port = bind.rpartition(":")
    return host, int(port)


class UvicornServer:
    """An ASGI app served on one address until it stops."""

    def __init__(self, app: ASGIApp, bind: str) -> None:
        host, port = split_bind(bind)
        config = uvicorn.Config(
            app, host=host, port=port, log_level="warning", access_log=False, lifespan="off"
        )
        self.server = uvicorn.Server(config)
        self.task: asyncio.Task[None] | None = None

    def enable_development_stop(self, process: ProcessName) -> None:
        """Allow this one lab launch to drain without sharing a Windows console.

        Args:
            process: Role that owns the per-launch signal file.
        """
        nonce = sys._xoptions.get("mc_dev_stop")
        if not isinstance(nonce, str) or os.environ.get("MC_PRODUCTION") != "false":
            return
        installation = Path(os.environ["MC_INSTALLATION_FILE"])
        signal_file = installation.with_name(f"{process}.{UUID(hex=nonce).hex}.stop")

        async def check_signal() -> None:
            if await asyncio.to_thread(signal_file.is_file):
                self.server.should_exit = True

        self.server.config.callback_notify = check_signal
        self.server.config.timeout_notify = 1

    async def start(self) -> asyncio.Task[None]:
        """Listen, and return the serving task once the address answers; raise when it cannot
        listen."""
        task = self.task = asyncio.create_task(self.server.serve())
        while not self.server.started:
            if task.done():
                task.result()  # raises what stopped it
                raise OSError("the server stopped before it listened")
            await asyncio.sleep(0.05)
        return task

    async def stop(self) -> None:
        """Request shutdown and wait for the serving task to finish."""
        self.server.should_exit = True
        if self.task is not None:
            with contextlib.suppress(Exception):
                await self.task


async def run_process(
    process: ProcessName,
    app: ASGIApp,
    bind: str,
    health: Health,
    startup: Startup,
    background: Background | None = None,
) -> int:
    """9.5, steps 3 to 7: serve the health check at 503 and nothing else, run the checks under one
    request id, then 200 and serve. A background task that fails (a Temporal client that is not
    merely waiting) is a defect: logged, printed as `INTERNAL_ERROR`, and the process stops."""
    serving = UvicornServer(ready_gate(health, app), bind)
    serving.enable_development_stop(process)
    serving_task = await serving.start()
    request_id = mint_request_id()
    refusals = await startup(request_id)
    if refusals:
        write_refusals(refusals, request_id)
        await serving.stop()
        return 1
    health.ready = True
    task = asyncio.create_task(background()) if background is not None else None
    if task is not None:
        # The background task ends normally once its work is set up (Temporal connected); the
        # process then serves on. Only its failure, or the server's own end, stops the process.
        await asyncio.wait({serving_task, task}, return_when=asyncio.FIRST_COMPLETED)
        error = task.exception() if task.done() and not task.cancelled() else None
        if isinstance(error, Exception):
            refused = RefusedToStart.from_defect(process, error)
            write_refusals(refused.refusals, refused.request_id)
            await serving.stop()
            return 1
    await asyncio.wait({serving_task})
    if task is not None and not task.done():
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
    return 0


def run_entry_point(
    process: ProcessName, serve: Callable[[ProcessSettings], Coroutine[Any, Any, int]]
) -> int:
    """Validate settings, serve the process and report its exit status.

    Args:
        process: The settings reader and process name.
        serve: Build and run this process with its validated settings.

    Returns:
        The serving exit status, or 1 after writing a refusal to stderr.
    """
    configure_log()
    environment = dict(os.environ)
    refused = settings_refusals(process, environment)
    if refused:
        write_refusals(refused)
        return 1
    try:
        settings = read_settings(process, environment)
        if settings.provider_proxy is not None:
            # Only the selected external clients may consume this route.
            for key in ("HTTPS_PROXY", "SSL_CERT_FILE", "https_proxy"):
                os.environ.pop(key, None)
        return asyncio.run(serve(settings))
    except RefusedToStart as error:
        write_refusals(error.refusals, error.request_id)
        return 1
    except Exception as error:  # any other fault: a defect, logged, in the refusal shape
        refused_by = RefusedToStart.from_defect(process, error)
        write_refusals(refused_by.refusals, refused_by.request_id)
        return 1


def installation_provider(settings: ProcessSettings) -> str:
    """The installation's default sandbox provider, `MC_SANDBOX_PROVIDER` or Docker (FV-D263,
    OR-1), set once for this process's compile, seal and planned stages."""
    from mission_control.domain.sandbox.sandbox_configuration import use_installation_provider

    return use_installation_provider(settings.values.get("MC_SANDBOX_PROVIDER"))
