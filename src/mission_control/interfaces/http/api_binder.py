"""The API binder (01, 7.4, the binders; R-01-44, R-01-48).

It mounts two routes, `POST /v1/reads/{name}` and `POST /v1/acts/{name}`, and passes the name and
the mode asked to the Operation dispatcher's `dispatch`, once. No route is mounted for one
operation, so an unknown name and a name sent under the other mode's path are both answered by the
dispatcher, in the refusal shape. It reads the bearer credential, `MC-Request-Id` and
`MC-Client-Release` from the headers, and the JSON object from the body, or from the part `request`
of a multipart body with the document's bytes from the part named for the document field; an empty
body is `{}`. It writes the envelope as the body, with status 200 for a reply and the status of
`to_wire` for refusals, and the headers `MC-Request-Id`, `MC-Release` and, for a passing fault,
`Retry-After`. It holds no rule.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any, Protocol

from starlette.datastructures import UploadFile
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import BaseRoute, Route

from mission_control.application.edge.edge_codes import request_invalid
from mission_control.domain.surface.edge_types import (
    CallContext,
    DispatchResult,
    JsonValue,
    OperationMode,
    Presented,
    Refusal,
    RegistrySnapshot,
)
from mission_control.domain.surface.surface_generator import envelope, routes, to_wire


class Dispatcher(Protocol):
    """What the binders call of the Operation dispatcher (7.6)."""

    async def dispatch(
        self,
        name: str,
        mode: OperationMode,
        presented: Presented,
        fields: Mapping[str, JsonValue],
        document: bytes | None,
    ) -> DispatchResult: ...

    async def dispatch_for_agent(
        self,
        name: str,
        mode: OperationMode,
        presented: Presented,
        fields: Mapping[str, JsonValue],
        document: bytes | None,
    ) -> DispatchResult: ...

    async def authenticate(
        self, presented: Presented, what: str
    ) -> tuple[str, CallContext | Refusal]: ...


def bearer(request: Request) -> str | None:
    """The credential of `Authorization: Bearer <token>`, or None."""
    header = request.headers.get("authorization")
    if header is None:
        return None
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer":
        return None
    return token.strip() or None


def answer(result: DispatchResult, snapshot: RegistrySnapshot) -> Response:
    """The envelope as the body, with the status and the headers of 7.4 and 12.5."""
    headers = {"MC-Request-Id": result.request_id, "MC-Release": snapshot.release}
    if not result.refusals:
        return JSONResponse(envelope(result), status_code=200, headers=headers)
    wire = to_wire(result.refusals, snapshot)
    if wire.retry_after_seconds is not None:
        headers["Retry-After"] = str(wire.retry_after_seconds)
    return JSONResponse(envelope(result), status_code=wire.status, headers=headers)


class ApiBinder:
    def __init__(self, dispatcher: Dispatcher, snapshot: RegistrySnapshot) -> None:
        self.dispatcher = dispatcher
        self.snapshot = snapshot
        self.documents = {route.name: route.document_field for route in routes(snapshot)}

    async def _read_body(self, request: Request, name: str) -> tuple[Any, bytes | None]:
        """The JSON value of the request, and the document's bytes; None for a body that holds no
        JSON value."""
        content_type = request.headers.get("content-type", "")
        if content_type.startswith("multipart/form-data"):
            form = await request.form()
            part = form.get("request")
            text = (await part.read()).decode("utf-8") if isinstance(part, UploadFile) else part
            document_field = self.documents.get(name)
            held = form.get(document_field) if document_field else None
            document = await held.read() if isinstance(held, UploadFile) else None
            if isinstance(held, str):
                document = held.encode("utf-8")
        else:
            text = (await request.body()).decode("utf-8", errors="replace")
            document = None
        if text is None or not text.strip():
            return {}, document
        try:
            return json.loads(text), document
        except ValueError:
            return None, document

    async def call(self, request: Request, mode: OperationMode) -> Response:
        name = request.path_params["name"]
        presented = Presented(
            token=bearer(request),
            transport="api",
            client_release=request.headers.get("mc-client-release"),
            request_id=request.headers.get("mc-request-id"),
        )
        fields, document = await self._read_body(request, name)
        if not isinstance(fields, dict):
            # Not one JSON object: the call is named and verified, then refused (7.6, the reason
            # `wrong_type` of REQUEST_INVALID, naming the body).
            request_id, call = await self.dispatcher.authenticate(presented, name)
            refusal = (
                call
                if isinstance(call, Refusal)
                else request_invalid(name, "wrong_type", field="body", expected="one JSON object")
            )
            return answer(DispatchResult(request_id, None, (refusal,)), self.snapshot)
        result = await self.dispatcher.dispatch(name, mode, presented, fields, document)
        return answer(result, self.snapshot)

    async def read(self, request: Request) -> Response:
        return await self.call(request, "read")

    async def act(self, request: Request) -> Response:
        return await self.call(request, "act")

    def routes(self) -> list[BaseRoute]:
        return [
            Route("/v1/reads/{name}", self.read, methods=["POST"]),
            Route("/v1/acts/{name}", self.act, methods=["POST"]),
        ]
