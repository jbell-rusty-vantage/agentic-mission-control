"""How each of the four processes starts and serves (01, 7.8 and 9.5): their one lifecycle.

`run_entry_point` is 9.5 for every entry point: the process's log; step 0 of the start-up checks,
the
settings, before anything is built from them; the entry point's modules; then `run_process`, which
listens with the health check at 503, runs the start-up checks, and on any refusal prints their
envelope as one line of JSON on standard error and exits 1, its health check never having answered
200 (R-01-11); otherwise the health check answers 200 and the process serves. A refusal before the
process serves is `RefusedToStart`, wherever it is found; any other fault before it serves is a
defect, written to the log and printed as `INTERNAL_ERROR` (R-01-62).

What the four entry points share is here once: their start-up checks (`make_startup_checks`), a
file they
need and cannot read (`RefusedToStart.unreadable_file`), and the object storage probe and check of
the API and the work
process (`build_object_storage`), which imports `adapters/storage/` only when called, so that the
scheduler process loads nothing of it (R-01-18; SD-103).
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

import uvicorn
from starlette.types import ASGIApp

from mission_control.adapters.postgres.scope import AsyncpgLoginPool
from mission_control.adapters.postgres.wrappers import functions
from mission_control.application.edge.edge_codes import log_event, request_invalid
from mission_control.application.edge.operation_dispatcher import fault_refusal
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
        """A file the process needs and cannot read: the cause written to the log under a request
        id,
        and the refusal `REQUEST_INVALID`, `document_unreadable`, naming the file and nothing of the
        cause, printed under the same id."""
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
        """Any other fault before a process serves, or in the installer: logged with a request id by
        the dispatcher's one mapping of faults, and `INTERNAL_ERROR` printed under the same id."""
        request_id = mint_request_id()
        return cls(fault_refusal(request_id, process, error), request_id=request_id)


def make_startup_checks(
    process: ProcessName,
    pools: tuple[AsyncpgLoginPool, ...],
    checks: tuple[NamedCheck, ...] = (),
    *,
    read_version: Callable[[AsyncpgLoginPool], Awaitable[Any]] = functions.contract_version,
) -> Startup:
    """A8's steps 1 to 3 for an entry point: its pools, then its checks."""

    async def startup(request_id: str) -> tuple[Refusal, ...]:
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
    """An entry point's `main`: the log, step 0, then `serve` with the settings step 0 passed."""
    configure_log()
    environment = dict(os.environ)
    refused = settings_refusals(process, environment)
    if refused:
        write_refusals(refused)
        return 1
    try:
        return asyncio.run(serve(read_settings(process, environment)))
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
