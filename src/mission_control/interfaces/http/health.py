"""The health check of each of the four processes, `GET /healthz` (01, 7.8; R-01-12).

It answers 503 until the process's start-up checks have passed and 200 after; it takes no
credential and returns no data, and it is not an operation. On the scheduler's and the work
process's health address every other path answers 404 (R-01-2). Until the checks pass, a process
answers nothing but its health check (`ready_gate`: R-01-11, a process serves only once its
start-up checks have passed). How a process starts and serves is the bootstrap's
(`bootstrap/serving.py`).
"""

from __future__ import annotations

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import BaseRoute, Route
from starlette.types import ASGIApp, Receive, Scope, Send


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


def ready_gate(health: Health, app: ASGIApp) -> ASGIApp:
    """The app, behind the health check: until the start-up checks pass, every request but
    `GET /healthz` is answered 503 with no data, and a websocket is closed (9.5, steps 3 to 7)."""

    async def gate(scope: Scope, receive: Receive, send: Send) -> None:
        if health.ready or scope["type"] == "lifespan" or scope.get("path") == "/healthz":
            await app(scope, receive, send)
        elif scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1013})
        else:
            await Response(status_code=503)(scope, receive, send)

    return gate
