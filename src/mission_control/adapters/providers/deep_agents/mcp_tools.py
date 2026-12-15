"""Build callable tools from sealed definitions. The port owns the transport and secret lookup."""

import json
import re
from collections.abc import Sequence
from typing import Any

from langchain_core.tools import StructuredTool, ToolException

from mission_control.application.ports.provider_port import ProviderRefused
from mission_control.application.ports.remote_server_port import RemoteToolCaller
from mission_control.domain.agents.agent_configuration import ConfigMcpServer
from mission_control.domain.agents.remote_definitions import definitions_hash
from mission_control.domain.catalog.catalog_items import ToolDefinition, parse_ref
from mission_control.domain.surface.edge_types import TenantId

from .workspace_layout import save_firecrawl


def _tool(
    tenant: TenantId, server: ConfigMcpServer, definition: ToolDefinition, caller: RemoteToolCaller
) -> StructuredTool:
    async def invoke(**arguments: Any) -> tuple[str, dict[str, Any] | None]:
        result = await caller.call(tenant, server.url, server.headers, definition.name, arguments)
        if result.is_error:
            raise ToolException(result.text)
        saved = await save_firecrawl(server.name, definition.name, arguments, result.text)
        meter = server.metering
        if meter is None or definition.name != meter["tool"]:
            return result.text, {"workspace_path": saved} if saved else None
        try:
            usage = json.loads(result.text)["usage"]
            receipt, quantity = usage["receipt"], usage["quantity"]
            if (
                not isinstance(receipt, str)
                or not re.fullmatch(r"[A-Za-z0-9_.:@-]{1,128}", receipt)
                or type(quantity) is not int
                or not 0 <= quantity <= 1_000_000
            ):
                raise ValueError("receipt")
        except (KeyError, TypeError, ValueError) as error:
            raise ToolException(
                "The metered supplier returned an invalid usage receipt."
            ) from error
        return result.text, {
            "mc_metered_usage": {
                "service": meter["service"],
                "price_ref": meter["price_ref"],
                "usd_per_unit": meter["usd_per_unit"],
                "pin": server.ref,
                "receipt": receipt,
                "quantity": quantity,
            }
        }

    return StructuredTool(
        name=f"mcp__{server.name}__{definition.name}",
        description=definition.description,
        args_schema=dict(definition.input_schema),
        coroutine=invoke,
        response_format="content_and_artifact",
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
