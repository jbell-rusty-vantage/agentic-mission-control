"""The health check of each of the four processes, and how a process serves (01, 7.8 and 9.5).

`GET /healthz` answers 503 until the process's start-up checks have passed and 200 after; it takes
no credential and returns no data, and it is not an operation (R-01-12). On the scheduler's and the
work process's health address every other path answers 404 (R-01-2).

`run_process` is 9.5's steps 3 to 7 for every entry point: it listens with the health check at
503, runs the start-up checks, and on any refusal prints their envelope as one line of JSON on
standard error and exits 1, its health check never having answered 200 (R-01-11); otherwise the
health check answers 200 and the process serves.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import sys
from collections.abc import Awaitable, Callable, Coroutine
from typing import Any

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import BaseRoute, Route
from starlette.types import ASGIApp

from mission_control.application.edge.startup import refusal_line
from mission_control.domain.surface.edge_types import Refusal

Startup = Callable[[], Awaitable[tuple[Refusal, ...]]]
Background = Callable[[], Coroutine[Any, Any, None]]


class Health:
    """Whether the process passed its start-up checks."""

    def __init__(self) -> None:
        self.ready = False

    async def answer(self, request: Request) -> Response:
        return Response(status_code=200 if self.ready else 503)


def health_route(health: Health) -> Route:
    return Route("/healthz", health.answer, methods=["GET"])


async def answer_not_found(request: Request, error: Exception) -> Response:
    return Response(status_code=404)


def make_app(health: Health, routes: list[BaseRoute] | None = None) -> Starlette:
    """The process's app: its health check, then its routes; any other path is 404, empty."""
    return Starlette(
        routes=[health_route(health), *(routes or [])],
        exception_handlers={404: answer_not_found},
    )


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


def configure_log() -> None:
    """The process's log: one line for each record on standard error, a JSON line as it was
    written (the verifier's `credential_refused`, the dispatcher's faults)."""
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stderr, force=True)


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
        sys.stderr.write(refusal_line(refusals) + "\n")
        sys.stderr.flush()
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
