"""List and call a remote MCP server over a bounded Streamable HTTP connection."""

import asyncio
import socket
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from typing import Any
from urllib.parse import urlsplit

import httpx2
from mcp import Client, MCPError
from mcp.client.streamable_http import streamable_http_client
from mcp.types import INVALID_REQUEST, METHOD_NOT_FOUND, PARSE_ERROR, TextContent
from pydantic import ValidationError

from mission_control.adapters.local.provider_proxy import MCP_HOSTS, ProviderProxy
from mission_control.application.people.secrets_module import (
    FixedResolver,
    SecretResolver,
    SecretUnavailable,
)
from mission_control.application.ports.blob_custody_port import BlobScope
from mission_control.application.ports.remote_server_port import RemoteToolResult
from mission_control.domain.agents.remote_definitions import (
    PROBE_SECONDS,
    ProbeFailed,
    public_address,
)
from mission_control.domain.catalog.catalog_items import MAX_TOOLS, ToolDefinition, read_tools
from mission_control.domain.json_value import JsonValue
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


def header_value(header: str, value: str) -> str:
    """An `Authorization` header carries the secret as a bearer token; any other, as it is."""
    return f"Bearer {value}" if header.lower() == "authorization" else value


@dataclass(frozen=True)
class McpServerClient:
    """A server's headers name secrets of the tenant's store (08, 7.6; 10, 7.5 rule 3): the API
    resolves them through the Secrets module at each probe, a session through the
    `FixedResolver` of the values its activity resolved once."""

    production: bool
    resolver: SecretResolver | None = None
    application: str = ""
    proxy: ProviderProxy | None = None

    def with_keys(self, keys: Mapping[str, str]) -> "McpServerClient":
        return replace(self, resolver=FixedResolver(keys))

    @asynccontextmanager
    async def _connect(
        self, tenant: TenantId, url: str, headers: Mapping[str, str]
    ) -> AsyncIterator[Client]:
        try:
            async with asyncio.timeout(PROBE_SECONDS):
                values = {}
                if headers:
                    if self.resolver is None:
                        raise ProbeFailed("secret")
                    try:
                        found = await self.resolver.resolve(
                            BlobScope(tenant, self.application), sorted(set(headers.values()))
                        )
                    except SecretUnavailable:
                        raise ProbeFailed("secret") from None
                    values = {
                        header: header_value(header, found[name])
                        for header, name in headers.items()
                    }
                options = (
                    self.proxy.options(url, MCP_HOSTS) if self.proxy and not self.production else {}
                )
                async with httpx2.AsyncClient(
                    headers=values, trust_env=False, timeout=PROBE_SECONDS, **options
                ) as http:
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
                        yield client
        except ProbeFailed:
            raise
        except Exception as exc:
            raise _cause(exc) from exc

    async def served(
        self, tenant: TenantId, url: str, headers: Mapping[str, str]
    ) -> tuple[ToolDefinition, ...]:
        async with self._connect(tenant, url, headers) as client:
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

    async def call(
        self,
        tenant: TenantId,
        url: str,
        headers: Mapping[str, str],
        tool: str,
        arguments: Mapping[str, JsonValue],
    ) -> RemoteToolResult:
        async with self._connect(tenant, url, headers) as client:
            result = await client.call_tool(tool, dict(arguments))
            text = "\n".join(
                block.text if isinstance(block, TextContent) else f"[{block.type}]"
                for block in result.content
            )
            return RemoteToolResult(text, result.is_error)
