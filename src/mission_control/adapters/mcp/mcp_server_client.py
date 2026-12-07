"""List the remote server's own tool definitions over Streamable HTTP."""

import asyncio
import socket
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from mcp import Client, MCPError
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client
from mcp.types import INVALID_REQUEST, METHOD_NOT_FOUND, PARSE_ERROR
from pydantic import ValidationError

from mission_control.domain.agents.remote_definitions import ProbeFailed, public_address
from mission_control.domain.catalog.catalog_items import MAX_TOOLS, ToolDefinition, read_tools
from mission_control.domain.surface.edge_types import TenantId


def _cause(exc: Exception) -> ProbeFailed:
    if isinstance(exc, ProbeFailed):
        return exc
    if isinstance(exc, ExceptionGroup):
        for nested in exc.exceptions:
            reason = _cause(nested)
            if reason.reason != "unreachable":
                return reason
    if isinstance(exc, MCPError) and exc.code in (INVALID_REQUEST, METHOD_NOT_FOUND, PARSE_ERROR):
        return ProbeFailed("not_mcp")
    if isinstance(exc, (ValidationError, ValueError)):
        return ProbeFailed("not_mcp")
    return ProbeFailed("unreachable")


@dataclass(frozen=True)
class McpServerClient:
    production: bool
    resolve_secret: Callable[[TenantId, str], str | None] | None = None

    async def served(
        self, tenant: TenantId, url: str, headers: Mapping[str, str]
    ) -> tuple[ToolDefinition, ...]:
        try:
            async with asyncio.timeout(20):
                values = {}
                for header, name in headers.items():
                    value = self.resolve_secret(tenant, name) if self.resolve_secret else None
                    if not value:
                        raise ProbeFailed("secret")
                    values[header] = value
                async with create_mcp_http_client(headers=values) as http:
                    if self.production:
                        endpoint = urlsplit(url)
                        host = endpoint.hostname
                        if not host:
                            raise ProbeFailed("not_mcp")
                        addresses = await asyncio.get_running_loop().getaddrinfo(
                            host,
                            endpoint.port or (443 if endpoint.scheme == "https" else 80),
                            type=socket.SOCK_STREAM,
                        )
                        if not addresses or not all(
                            public_address(str(a[4][0])) for a in addresses
                        ):
                            raise ProbeFailed("private_host")
                        address = str(addresses[0][4][0])

                        async def pin_address(request: Any) -> None:
                            # Dial the checked address while keeping the HTTP Host and TLS identity.
                            request.url = request.url.copy_with(host=address)
                            request.extensions["sni_hostname"] = host

                        http.event_hooks["request"].append(pin_address)
                    transport = streamable_http_client(url, http_client=http)
                    async with Client(transport, cache=None) as client:
                        tools: list[dict[str, object]] = []
                        cursor = None
                        seen: set[str] = set()
                        while True:
                            page = await client.list_tools(cursor=cursor)
                            if len(tools) + len(page.tools) > MAX_TOOLS:
                                raise ProbeFailed("too_many")
                            tools.extend(
                                {
                                    "name": t.name,
                                    "description": t.description or "",
                                    "input_schema": t.input_schema,
                                }
                                for t in page.tools
                            )
                            cursor = page.next_cursor
                            if cursor is None:
                                return read_tools(tools, served=True)
                            if cursor in seen:
                                raise ProbeFailed("not_mcp")
                            seen.add(cursor)
        except ProbeFailed:
            raise
        except Exception as exc:
            raise _cause(exc) from exc
