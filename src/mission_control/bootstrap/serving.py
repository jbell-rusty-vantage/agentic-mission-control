"""How each of the four processes starts and serves (01, 7.8 and 9.5): their one lifecycle.

`start` is 9.5 for every entry point: the process's log; step 0 of the start-up checks, the
settings, before anything is built from them; the entry point's modules; then `run_process`, which
listens with the health check at 503, runs the start-up checks, and on any refusal prints their
envelope as one line of JSON on standard error and exits 1, its health check never having answered
200 (R-01-11); otherwise the health check answers 200 and the process serves. A refusal before the
process serves is `RefusedToStart`, wherever it is found; any other fault before it serves is a
defect, written to the log and printed as `INTERNAL_ERROR` (R-01-62).

What the four entry points share is here once: their start-up checks (`startup_of`), a file they
need and cannot read (`unreadable`), and the object storage probe and check of the API and the work
process (`object_storage_of`), which imports `adapters/storage/` only when called, so that the
scheduler process loads nothing of it (R-01-18; SD-103).
"""

from __future__ import annotations

import asyncio
import contextlib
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
from mission_control.application.edge.show_status import PROBE_SECONDS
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
    from mission_control.adapters.storage.object_storage_probe import ObjectStorageProbe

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


def unreadable(process: str, path: str | Path, error: BaseException) -> RefusedToStart:
    """A file the process needs and cannot read: the cause written to the log under a request id,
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
    return RefusedToStart(refusal, request_id=request_id)


def defect(process: str, error: Exception) -> RefusedToStart:
    """Any other fault before a process serves, or in the installer: logged with a request id by
    the dispatcher's one mapping of faults, and `INTERNAL_ERROR` printed under the same id."""
    request_id = mint_request_id()
    return RefusedToStart(fault_refusal(request_id, process, error), request_id=request_id)


def startup_of(
    process: ProcessName,
    pools: tuple[AsyncpgLoginPool, ...],
    checks: tuple[NamedCheck, ...] = (),
) -> Startup:
    """A8's steps 1 to 3 for an entry point: its pools, then its checks."""

    async def startup(request_id: str) -> tuple[Refusal, ...]:
        return await startup_checks(
            process,
            pools,
            checks,
            read_version=functions.contract_version,
            minimum=CONTRACT_MIN,
            below=CONTRACT_BELOW,
            request_id=request_id,
        )

    return startup


def object_storage_of(
    process: ProcessName, settings: ProcessSettings
) -> tuple[ObjectStorageProbe, NamedCheck]:
    """The object storage probe of 7.3 and the check of 7.8, over the endpoint the settings name;
    a key file that cannot be read refuses the start."""
    from mission_control.adapters.storage.object_storage_probe import (  # the scheduler loads none
        KEY_FILE,
        ObjectStorageEndpoint,
        ObjectStorageProbe,
    )

    try:
        endpoint = ObjectStorageEndpoint.from_settings(settings.values)
    except (OSError, ValueError) as error:
        raise unreadable(process, settings.text(KEY_FILE), error) from None
    probe = ObjectStorageProbe(endpoint, PROBE_SECONDS)
    return probe, object_storage_check(process, probe.reachable)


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


class Serving:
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
    serving = Serving(ready_gate(health, app), bind)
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
            refused = defect(process, error)
            write_refusals(refused.refusals, refused.request_id)
            await serving.stop()
            return 1
    await asyncio.wait({serving_task})
    if task is not None and not task.done():
        task.cancel()
    return 0


def start(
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
        refused_by = defect(process, error)
        write_refusals(refused_by.refusals, refused_by.request_id)
        return 1
