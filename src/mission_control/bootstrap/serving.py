"""How each of the four processes starts and serves (01, 7.8 and 9.5): their one lifecycle.

`start` is 9.5 for every entry point: the process's log; step 0 of the start-up checks, the
settings, before anything is built from them; the entry point's modules; then `run_process`, which
listens with the health check at 503, runs the start-up checks, and on any refusal prints their
envelope as one line of JSON on standard error and exits 1, its health check never having answered
200 (R-01-11); otherwise the health check answers 200 and the process serves. A refusal before the
process serves is `RefusedToStart`, wherever it is found.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import sys
from collections.abc import Awaitable, Callable, Coroutine
from typing import Any

import uvicorn
from starlette.types import ASGIApp

from mission_control.application.edge.startup import refusal_line, settings_refusals
from mission_control.bootstrap.settings import ProcessSettings, read_settings
from mission_control.domain.surface.edge_types import ProcessName, Refusal
from mission_control.interfaces.http.health import Health

Startup = Callable[[], Awaitable[tuple[Refusal, ...]]]
Background = Callable[[], Coroutine[Any, Any, None]]


class RefusedToStart(Exception):
    """Refusals found before a process serves, or before the installer writes: printed as one
    envelope on standard error, and the exit is 1."""

    def __init__(self, *refusals: Refusal) -> None:
        super().__init__(refusals[0].why)
        self.refusals = refusals


def write_refusals(refusals: tuple[Refusal, ...]) -> None:
    sys.stderr.write(refusal_line(refusals) + "\n")
    sys.stderr.flush()


def configure_log() -> None:
    """The process's log: one line for each record on standard error, a JSON line as it was
    written (the verifier's `credential_refused`, the dispatcher's faults)."""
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

    async def start(self) -> None:
        """Listen, and return once the address answers; raise when it cannot listen."""
        self.task = asyncio.create_task(self.server.serve())
        while not self.server.started:
            if self.task.done():
                self.task.result()  # raises what stopped it
                raise OSError("the server stopped before it listened")
            await asyncio.sleep(0.05)

    async def wait(self) -> None:
        if self.task is not None:
            await self.task

    async def stop(self) -> None:
        self.server.should_exit = True
        if self.task is not None:
            with contextlib.suppress(Exception):
                await self.task


async def run_process(
    app: ASGIApp,
    bind: str,
    health: Health,
    startup: Startup,
    background: Background | None = None,
) -> int:
    """9.5, steps 3 to 7: serve the health check at 503, run the checks, then 200 and serve."""
    serving = Serving(app, bind)
    await serving.start()
    refusals = await startup()
    if refusals:
        write_refusals(refusals)
        await serving.stop()
        return 1
    health.ready = True
    task = asyncio.create_task(background()) if background is not None else None
    try:
        await serving.wait()
    finally:
        if task is not None:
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
        write_refusals(error.refusals)
        return 1
