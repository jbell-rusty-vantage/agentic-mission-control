"""The API binder (01, 7.4, the binders; R-01-44, R-01-48).

It mounts two routes, `POST /v1/reads/{name}` and `POST /v1/acts/{name}`, and passes the name and
the mode asked to the Operation dispatcher's `dispatch`, once. No route is mounted for one
operation, so an unknown name and a name sent under the other mode's path are both answered by the
dispatcher, in the refusal shape. It reads the bearer credential, `MC-Request-Id` and
`MC-Client-Release` from the headers, and the JSON value of the body, or of the part `request` of a
multipart body with the document's bytes from the part named for the document field; an empty body
is `{}`, and a body that holds no JSON value is null, which the dispatcher refuses as it refuses
any value that is not one JSON object. It writes the envelope as the body, with status 200 for a
reply and the status of `to_wire` for refusals, and the headers `MC-Request-Id`, `MC-Release` and,
for a passing fault, `Retry-After`. It holds no rule.
"""

from __future__ import annotations

import json
from dataclasses import replace
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from .pages.people_pages import PeoplePages

from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException
from starlette.formparsers import MultiPartException
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import BaseRoute, Route

from mission_control.application.edge.edge_codes import edge_refusal
from mission_control.domain.surface.edge_types import (
    CallContext,
    DispatchResult,
    JsonValue,
    OperationMode,
    Presented,
    Refusal,
    RegistrySnapshot,
)
from mission_control.domain.surface.materialize import Operations
from mission_control.domain.surface.surface_generator import envelope, to_wire


class Dispatch(Protocol):
    """What the binders call of the Operation dispatcher (7.6)."""

    async def dispatch(
        self,
        name: str,
        mode: OperationMode,
        presented: Presented,
        fields: JsonValue,
        document: bytes | None,
    ) -> DispatchResult: ...

    async def dispatch_with_retry(
        self,
        name: str,
        mode: OperationMode,
        presented: Presented,
        fields: JsonValue,
        document: bytes | None,
    ) -> DispatchResult: ...

    async def authenticate(
        self, presented: Presented, what: str
    ) -> tuple[str, CallContext | Refusal]: ...


def stated_request_id(given: object) -> str | None:
    """A request id a caller stated in a JSON value (an MCP tool's argument, a Socket.IO `auth`):
    None when it stated none, a string as given, and anything else as `""`, so that the dispatcher
    refuses it (A5, step 0) and never replaces it in silence. The one rule of the binders."""
    if given is None:
        return None
    return given if isinstance(given, str) else ""


def bearer_of(header: str | None) -> str | None:
    """The credential of an `Authorization: Bearer <token>` header, or None: the one reader of the
    bearer credential, on the API, on `/mcp` and at a Socket.IO connect."""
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


def read_json(raw: bytes) -> JsonValue:
    """The JSON value of a body's bytes: `{}` for an empty body, null for bytes that are not
    UTF-8 JSON. `dispatch` refuses every value that is not one JSON object (A5, `parse`)."""
    if not raw.strip():
        return {}
    try:
        value: JsonValue = json.loads(raw.decode("utf-8"))
    except ValueError:  # UnicodeDecodeError among them
        return None
    return value


class ApiBinder:
    """Decode API requests, forward them to dispatch and send the published envelope."""

    def __init__(
        self, dispatcher: Dispatch, operations: Operations, pages: PeoplePages | None = None
    ) -> None:
        self.pages = pages
        self.dispatcher = dispatcher
        self.operations = operations
        self.documents = {
            operation.facts.name: operation.facts.document_field
            for operation in operations.by_name.values()
            if "api" in operation.facts.surfaces
        }

    async def read_multipart(self, request: Request, name: str) -> tuple[JsonValue, bytes | None]:
        """The part `request` as JSON, and the bytes of the part named for the document field."""
        try:
            form = await request.form()
        except (MultiPartException, HTTPException):  # a body that does not parse holds
            # no JSON value; any other fault rises to the dispatcher's mapping
            return None, None
        part = form.get("request")
        if part is None:  # no part `request`: the body holds no JSON object
            fields: JsonValue = None
        else:
            raw = await part.read() if isinstance(part, UploadFile) else part.encode("utf-8")
            fields = read_json(raw)
        document_field = self.documents.get(name)
        held = form.get(document_field) if document_field else None
        if isinstance(held, UploadFile):
            return fields, await held.read()
        return fields, held.encode("utf-8") if isinstance(held, str) else None

    def read_like_mcp(
        self, name: str, fields: JsonValue, document: bytes | None, presented: Presented
    ) -> tuple[JsonValue, bytes | None, Presented]:
        """A JSON body takes what an MCP tool's arguments take (2026-12-10, the coordinator was
        refused both): the document field as text (`manifest` for compose, check, submit) and
        `request_id`, which the `MC-Request-Id` header still wins over."""
        if not isinstance(fields, dict):
            return fields, document, presented
        fields = dict(fields)
        document_field = self.documents.get(name)
        text = fields.get(document_field) if document_field else None
        if document_field and isinstance(text, str):
            fields.pop(document_field)
            document = text.encode("utf-8")
        if "request_id" in fields:
            stated = stated_request_id(fields.pop("request_id"))
            if presented.request_id is None:
                presented = replace(presented, request_id=stated)
        return fields, document, presented

    async def call(self, request: Request, mode: OperationMode) -> Response:
        """Dispatch the named read or act and encode its response."""
        name = request.path_params["name"]
        presented = Presented(
            token=bearer_of(request.headers.get("authorization")),
            transport="api",
            client_release=request.headers.get("mc-client-release"),
            request_id=request.headers.get("mc-request-id"),
        )
        session = self._presented_from_page_session(request, presented, name, mode)
        if isinstance(session, Response):
            return session
        presented = session
        if request.headers.get("content-type", "").startswith("multipart/form-data"):
            fields, document = await self.read_multipart(request, name)
        else:
            fields, document = read_json(await request.body()), None
            fields, document, presented = self.read_like_mcp(name, fields, document, presented)
        result = await self.dispatcher.dispatch(name, mode, presented, fields, document)
        return answer(result, self.operations.snapshot)

    def _presented_from_page_session(
        self, request: Request, presented: Presented, name: str, mode: OperationMode
    ) -> Presented | Response:
        """Use the signed-in page session for ordinary reads and acts. A session that is not one
        (another origin, a bad page token) is answered as vaguely as a sign-in page answers."""
        pages = self.pages
        if pages is None or presented.token or not request.cookies.get("mc_person"):
            return presented
        if not pages.origin_matches(request):
            return JSONResponse({"state": "unavailable"}, status_code=403)
        try:
            session = pages.session(request, presented.request_id)
        except ValueError:
            return JSONResponse({"state": "unavailable"}, status_code=403)
        # The sign-in's cookie is not a confirmation: an act a person confirms on its page with a
        # passkey (`signed_on_page`) is refused here as the edge refuses one sent with no passkey.
        operation = self.operations.by_name.get(name)
        if mode == "act" and operation is not None and operation.spec.signed_on_page:
            refusal = edge_refusal("CONFIRMATION_REQUIRED", name)
            unconfirmed = DispatchResult(str(session.request_id), None, (refusal,))
            return answer(unconfirmed, self.operations.snapshot)
        return replace(session, transport="api")

    async def read(self, request: Request) -> Response:
        """Serve a request sent to the reads route."""
        return await self.call(request, "read")

    async def act(self, request: Request) -> Response:
        """Serve a request sent to the acts route."""
        return await self.call(request, "act")

    def routes(self) -> list[BaseRoute]:
        """Mount the API read and act routes."""
        return [
            Route("/v1/reads/{name}", self.read, methods=["POST"]),
            Route("/v1/acts/{name}", self.act, methods=["POST"]),
        ]
