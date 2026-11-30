"""The MCP binder: the MCP server at `/mcp` of the API process (01, 7.4, the binders; ruling R-C).

Streamable HTTP with no session (R-01-47): every request is one JSON-RPC message posted to `/mcp`
with the bearer credential, answered with one JSON body, and no response carries a session id. A
tool call needs no earlier request on the same connection. `GET` opens no stream: 405.

- `tools/list`: the dispatcher's `authenticate(presented, "tools/list")`, then `mcp_tools` for the
  caller's kind.
- `tools/call`: `dispatch_for_agent` once, with the tool's name, the mode of the entry of that name
  (`read` when no entry has it: the dispatcher then refuses the name), and the arguments, of which
  `request_id` is taken out and passed as the request id. A reply, or any refusal but that of the
  credential, is a tool result with the envelope as its structured content, marked as an error when
  it holds refusals.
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

from mission_control.domain.surface.edge_types import (
    DispatchResult,
    JsonValue,
    OperationMode,
    Presented,
    Refusal,
    RegistrySnapshot,
)
from mission_control.domain.surface.surface_generator import envelope, mcp_tools, to_wire
from mission_control.interfaces.http.api_binder import Dispatcher, bearer

SERVER_NAME = "mission-control"
PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
# JSON-RPC's own errors.
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602


def rpc_error(message_id: JsonValue, code: int, message: str, status: int = 200) -> Response:
    body = {"jsonrpc": "2.0", "id": message_id, "error": {"code": code, "message": message}}
    return JSONResponse(body, status_code=status)


def rpc_result(message_id: JsonValue, result: Mapping[str, Any], request_id: str) -> Response:
    body = {"jsonrpc": "2.0", "id": message_id, "result": result}
    return JSONResponse(body, headers={"MC-Request-Id": request_id})


class McpBinder:
    def __init__(self, dispatcher: Dispatcher, snapshot: RegistrySnapshot) -> None:
        self.dispatcher = dispatcher
        self.snapshot = snapshot

    def on_transport(self, result: DispatchResult) -> Response:
        """A refusal answered on the transport: the envelope as the body."""
        status = to_wire(result.refusals, self.snapshot).status
        headers = {"MC-Request-Id": result.request_id, "MC-Release": self.snapshot.release}
        return JSONResponse(envelope(result), status_code=status, headers=headers)

    def presented(self, request: Request, request_id: str | None) -> Presented:
        return Presented(
            token=bearer(request), transport="mcp", client_release=None, request_id=request_id
        )

    async def handle(self, request: Request) -> Response:
        try:
            message = json.loads(await request.body())
        except ValueError:
            return rpc_error(None, PARSE_ERROR, "The body is not JSON.", status=400)
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            return rpc_error(None, INVALID_REQUEST, "One JSON-RPC 2.0 message.", status=400)
        method = message.get("method")
        message_id = message.get("id")
        params = message.get("params") or {}
        if not isinstance(method, str) or not isinstance(params, dict):
            return rpc_error(message_id, INVALID_REQUEST, "A method and its params.", status=400)
        if method == "tools/call":
            return await self.call_tool(request, message_id, params)
        what = "tools/list" if method == "tools/list" else method
        request_id, call = await self.dispatcher.authenticate(self.presented(request, None), what)
        if isinstance(call, Refusal):
            return self.on_transport(DispatchResult(request_id, None, (call,)))
        if "id" not in message:  # a notification: nothing to answer
            return Response(status_code=202, headers={"MC-Request-Id": request_id})
        if method == "initialize":
            asked = params.get("protocolVersion")
            version = asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0]
            result = {
                "protocolVersion": version,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": SERVER_NAME, "version": self.snapshot.release},
            }
            return rpc_result(message_id, result, request_id)
        if method == "ping":
            return rpc_result(message_id, {}, request_id)
        if method == "tools/list":
            kind = call.actor_chain[-1].kind
            tools = [
                {
                    "name": tool.name,
                    "description": tool.description,
                    "inputSchema": dict(tool.input_schema),
                    "_meta": {"group": tool.group},
                }
                for tool in mcp_tools(self.snapshot, kind)
            ]
            return rpc_result(message_id, {"tools": tools}, request_id)
        return rpc_error(message_id, METHOD_NOT_FOUND, f"No method {method}.")

    async def call_tool(
        self, request: Request, message_id: JsonValue, params: Mapping[str, Any]
    ) -> Response:
        name = params.get("name")
        arguments = params.get("arguments") or {}
        if not isinstance(name, str) or not isinstance(arguments, dict):
            return rpc_error(message_id, INVALID_PARAMS, "A tool's name and its arguments.")
        fields = dict(arguments)
        given = fields.pop("request_id", None)
        request_id = None if given is None else given if isinstance(given, str) else ""
        facts = self.snapshot.entries.get(name)
        mode: OperationMode = facts.mode if facts is not None else "read"
        document: bytes | None = None
        if facts is not None and facts.document_field is not None:
            text = fields.pop(facts.document_field, None)
            document = text.encode("utf-8") if isinstance(text, str) else None
        presented = self.presented(request, request_id)
        result = await self.dispatcher.dispatch_for_agent(name, mode, presented, fields, document)
        if result.refusals and result.refusals[0].code == "UNAUTHENTICATED":
            return self.on_transport(result)
        body = envelope(result)
        tool_result = {
            "content": [{"type": "text", "text": json.dumps(body, ensure_ascii=False)}],
            "structuredContent": body,
            "isError": bool(result.refusals),
        }
        return rpc_result(message_id, tool_result, result.request_id)

    async def refuse_stream(self, request: Request) -> Response:
        return Response(status_code=405, headers={"Allow": "POST"})

    def routes(self) -> list[BaseRoute]:
        return [
            Route("/mcp", self.handle, methods=["POST"]),
            Route("/mcp", self.refuse_stream, methods=["GET", "DELETE"]),
        ]
