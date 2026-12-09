"""Check a unit's pinned MCP definitions before its first session is materialized."""

import asyncio
from collections.abc import Sequence

from mission_control.application.ports.faults import ServiceUnavailable
from mission_control.application.ports.provider_port import ProviderRefused
from mission_control.application.ports.remote_server_port import RemoteServerProbe
from mission_control.domain.agents.agent_configuration import ConfigMcpServer
from mission_control.domain.agents.remote_definitions import (
    DefinitionsDifference,
    ProbeFailed,
    compare_definitions,
)
from mission_control.domain.record.entry_types import CatalogUse
from mission_control.domain.surface.edge_types import TenantId


async def check_session_definitions(
    servers: Sequence[ConfigMcpServer], tenant: TenantId, probe: RemoteServerProbe
) -> None:
    replies = await asyncio.gather(
        *(probe.served(tenant, server.url, server.headers) for server in servers),
        return_exceptions=True,
    )
    for server, reply in zip(servers, replies, strict=True):
        uses = (CatalogUse(server.ref, server.hash),)
        if isinstance(reply, ProbeFailed):
            if reply.reason == "unreachable":
                raise ServiceUnavailable(f"mcp:{server.name}") from reply
            raise ProviderRefused("REMOTE_SERVER_UNREADABLE", reply.reason, uses=uses) from reply
        if isinstance(reply, BaseException):
            raise reply
        diff = compare_definitions(server.definitions, reply)
        if server.exposed:
            exposed = set(server.tools)
            # Lead's reading (CP1, owner to confirm): an item that names the tools its sessions
            # are given (08's `tools`) is compared on those tools. A tool the server adds, or
            # one the session is never given, is not what was approved for the session; an
            # exposed tool removed or changed still refuses (SD-97). An item that names no
            # `tools` is compared whole, as 08's A6 and 9.6 say.
            diff = DefinitionsDifference(
                (),
                tuple(n for n in diff.removed if n in exposed),
                tuple(n for n in diff.changed if n in exposed),
            )
        for reason, names in (
            ("added", diff.added),
            ("removed", diff.removed),
            ("changed", diff.changed),
        ):
            if names:
                raise ProviderRefused("REMOTE_DEFINITIONS_CHANGED", reason, uses=uses)
