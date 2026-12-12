"""The MCP binder: the MCP server at `/mcp` of the API process (01, 7.4, the binders; ruling R-C).

Streamable HTTP with no session (R-01-47): every request is one JSON-RPC message posted to `/mcp`
with the bearer credential, answered with one JSON body, and no response carries a session id. A
tool call needs no earlier request on the same connection. `GET` opens no stream: 405.

- `tools/list`: the dispatcher's `authenticate(presented, "tools/list")`, then `mcp_tools` for the
  caller's kind.
- `tools/call`: `dispatch_with_retry` once, with the tool's name, the mode of the entry of that name
  (`read` when no entry has it: the dispatcher then refuses the name), and the arguments, of which
  `request_id` is taken out and passed as the request id. A reply, or any refusal but that of the
  credential, is a tool result: its text the operation's rendered reply (`rendered_reply`, the
  same text `missionctl` prints), the envelope as its structured content, marked as an error when
  it holds refusals (U17).
- A call with no credential, or one the verifier refuses, is answered on the transport with status
  401 and the envelope as its body; any other refusal of `authenticate` with the status of
  `to_wire`.
- `initialize`, `ping` and the notifications are the protocol's own: each is authenticated like
  `tools/list`, with its method's name standing for the operation's.

The server's text never names the command line (R-01-46). The binder holds no rule.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import BaseRoute, Route

from mission_control.application.edge.request_parse import mint_request_id
from mission_control.domain.surface.edge_types import (
    DispatchResult,
    JsonValue,
    OperationMode,
    Presented,
    Refusal,
)
from mission_control.domain.surface.materialize import BoundOperation, Operations
from mission_control.domain.surface.rendered_reply import refused_text, result_text
from mission_control.domain.surface.surface_generator import (
    CommandSpec,
    cli_commands,
    envelope,
    mcp_tools,
    tool_list_items,
)
from mission_control.interfaces.http.api_binder import (
    Dispatch,
    answer,
    bearer_of,
    stated_request_id,
)

SERVER_NAME = "mission-control"
PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
# JSON-RPC's own errors.
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602


class McpBinder:
    """Serve MCP tools from the published operations and their dispatch bindings."""

    def __init__(self, dispatcher: Dispatch, operations: Operations) -> None:
        self.dispatcher = dispatcher
        self.operations = operations
        # `next` lines stay in operation form over MCP (R-01-46); the commands are passed so the
        # text is made as `missionctl` makes it.
        self.commands: Mapping[str, CommandSpec] = {
            command.name: command for command in cli_commands(operations.snapshot)
        }

    def on_transport(self, result: DispatchResult) -> Response:
        """A refusal answered on the transport: the envelope as the body, with the status, the
        headers and the wait the API gives it (`api_binder.answer`)."""
        return answer(result, self.operations.snapshot)

    def headers(self, request_id: str | None) -> dict[str, str]:
        """`MC-Release` and `MC-Request-Id` on every answer (12.5; R-01-55): the call's request id,
        or, for an answer that names no call (a body that is not JSON-RPC, a GET), a new one."""
        return {
            "MC-Release": self.operations.snapshot.release,
            "MC-Request-Id": request_id if request_id is not None else mint_request_id(),
        }

    def rpc_error(
        self, message_id: JsonValue, code: int, message: str, status: int = 200
    ) -> Response:
        """Return a JSON-RPC protocol error."""
        body = {"jsonrpc": "2.0", "id": message_id, "error": {"code": code, "message": message}}
        return JSONResponse(body, status_code=status, headers=self.headers(None))

    def rpc_result(
        self, message_id: JsonValue, result: Mapping[str, Any], request_id: str
    ) -> Response:
        """Return an MCP result envelope with its request headers."""
        body = {"jsonrpc": "2.0", "id": message_id, "result": result}
        return JSONResponse(body, headers=self.headers(request_id))

    def presented(self, request: Request, request_id: str | None) -> Presented:
        """Read the credential and the request id supplied to MCP."""
        return Presented(
            token=bearer_of(request.headers.get("authorization")),
            transport="mcp",
            client_release=None,
            request_id=request_id,
        )

    async def handle(self, request: Request) -> Response:
        """Handle one MCP request or acknowledge an authenticated notification."""
        try:
            message = json.loads(await request.body())
        except ValueError:
            return self.rpc_error(None, PARSE_ERROR, "The body is not JSON.", status=400)
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            return self.rpc_error(None, INVALID_REQUEST, "One JSON-RPC 2.0 message.", status=400)
        method = message.get("method")
        message_id = message.get("id")
        params = message.get("params", {})
        if not isinstance(method, str) or not isinstance(params, dict):
            return self.rpc_error(
                message_id, INVALID_REQUEST, "A method and its params.", status=400
            )
        if method == "tools/call" and "id" in message:
            return await self.call_tool(request, message_id, params)
        request_id, call = await self.dispatcher.authenticate(self.presented(request, None), method)
        if isinstance(call, Refusal):
            return self.on_transport(DispatchResult(request_id, None, (call,)))
        if "id" not in message:  # a notification: nothing to answer
            return Response(status_code=202, headers=self.headers(request_id))
        if method == "initialize":
            asked = params.get("protocolVersion")
            version = asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0]
            result = {
                "protocolVersion": version,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": SERVER_NAME, "version": self.operations.snapshot.release},
            }
            return self.rpc_result(message_id, result, request_id)
        if method == "ping":
            return self.rpc_result(message_id, {}, request_id)
        if method == "tools/list":
            tools = tool_list_items(
                tuple(
                    tool
                    for tool in mcp_tools(self.operations.snapshot, call.actor_chain[-1].kind)
                    if call.authority_reader.allows(tool.name)
                )
            )
            return self.rpc_result(message_id, {"tools": tools}, request_id)
        return self.rpc_error(message_id, METHOD_NOT_FOUND, f"No method {method}.")

    async def call_tool(
        self, request: Request, message_id: JsonValue, params: Mapping[str, Any]
    ) -> Response:
        """Decode and dispatch a tool call using its published mode and document field."""
        name = params.get("name")
        if not isinstance(name, str):
            return self.rpc_error(message_id, INVALID_PARAMS, "A tool's name.")
        # The arguments pass as given, absent as `{}`: the dispatcher refuses a value that is not
        # one JSON object (A5, `parse`), as it does on the API.
        fields: JsonValue = params.get("arguments", {})
        given = None
        if isinstance(fields, dict):
            fields = dict(fields)
            given = fields.pop("request_id", None)
        request_id = stated_request_id(given)
        operation = self.operations.by_name.get(name)
        facts = operation.facts if operation is not None else None
        mode: OperationMode = facts.mode if facts is not None else "read"
        document: bytes | None = None
        if facts is not None and facts.document_field is not None and isinstance(fields, dict):
            text = fields.pop(facts.document_field, None)
            document = text.encode("utf-8") if isinstance(text, str) else None
        presented = self.presented(request, request_id)
        result = await self.dispatcher.dispatch_with_retry(name, mode, presented, fields, document)
        if result.refusals and result.refusals[0].code == "UNAUTHENTICATED":
            return self.on_transport(result)
        tool_result = {
            "content": [{"type": "text", "text": self.text_of(name, operation, result)}],
            "structuredContent": envelope(result),
            "isError": bool(result.refusals),
        }
        return self.rpc_result(message_id, tool_result, result.request_id)

    def text_of(self, name: str, operation: BoundOperation | None, result: DispatchResult) -> str:
        """The tool result's text: the operation's rendered reply, or its refusal; a name that
        resolves to no operation is refused under the name as given."""
        render = operation.spec.render if operation is not None else None
        if operation is None or render is None:
            return refused_text(name, result.refusals, result.request_id)
        return result_text(result, operation.spec.title, render, "mcp", self.commands)

    async def refuse_stream(self, request: Request) -> Response:
        """Advertise the supported HTTP method."""
        return Response(status_code=405, headers={"Allow": "POST", **self.headers(None)})

    def routes(self) -> list[BaseRoute]:
        """Mount the MCP endpoint."""
        return [
            Route("/mcp", self.handle, methods=["POST"]),
            Route("/mcp", self.refuse_stream, methods=["GET", "DELETE"]),
        ]
