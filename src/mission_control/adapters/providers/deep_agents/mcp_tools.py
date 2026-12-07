"""Build callable tools from sealed definitions. The port owns the transport and secret lookup."""

from collections.abc import Sequence
from typing import Any

from langchain_core.tools import StructuredTool, ToolException

from mission_control.application.ports.provider_port import ProviderRefused
from mission_control.application.ports.remote_server_port import RemoteToolCaller
from mission_control.domain.agents.agent_configuration import ConfigMcpServer
from mission_control.domain.agents.remote_definitions import definitions_hash
from mission_control.domain.catalog.catalog_items import ToolDefinition, parse_ref
from mission_control.domain.surface.edge_types import TenantId


def _tool(
    tenant: TenantId, server: ConfigMcpServer, definition: ToolDefinition, caller: RemoteToolCaller
) -> StructuredTool:
    async def invoke(**arguments: Any) -> str:
        result = await caller.call(tenant, server.url, server.headers, definition.name, arguments)
        if result.is_error:
            raise ToolException(result.text)
        return result.text

    return StructuredTool(
        name=f"mcp__{server.name}__{definition.name}",
        description=definition.description,
        args_schema=dict(definition.input_schema),
        coroutine=invoke,
        metadata={"mcp": server.ref},
        handle_tool_error=True,
    )


def mcp_tools(
    tenant: TenantId, servers: Sequence[ConfigMcpServer], caller: RemoteToolCaller | None
) -> list[StructuredTool]:
    tools = []
    names: set[str] = set()
    for server in servers:
        parts = parse_ref(server.ref)
        definitions = {definition.name: definition for definition in server.definitions}
        if (
            caller is None
            or parts is None
            or parts.moving
            or parts.kind != "mcp_server"
            or parts.item != server.name
            or definitions_hash(server.definitions) != server.definitions_hash
            or not set(server.tools) <= definitions.keys()
        ):
            raise ProviderRefused("CONFIGURATION_CHANGED", "configuration")
        for name in server.tools:
            tool = _tool(tenant, server, definitions[name], caller)
            if tool.name in names:
                raise ProviderRefused("CONFIGURATION_CHANGED", "configuration")
            names.add(tool.name)
            tools.append(tool)
    return tools
