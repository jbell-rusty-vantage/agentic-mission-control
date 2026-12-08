"""Bind release-research credentials to one tenant, HTTPS endpoint, and header."""

import os
from collections.abc import Mapping

from mission_control.adapters.mcp.mcp_server_client import McpServerClient
from mission_control.domain.surface.edge_types import TenantId

_BINDINGS = {
    ("https://mcp.tavily.com/mcp/", "tavily_search_key"): "TAVILY_API_KEY",
    ("https://mcp.firecrawl.dev/v2/mcp", "firecrawl_scrape_key"): "FIRECRAWL_API_KEY",
    # The component seed's servers (FV-D264) name the secret store's secrets (10, MCB-28); until
    # the work and API processes read the store, the same two variables stand behind them.
    ("https://mcp.tavily.com/mcp/", "tavily_api_key"): "TAVILY_API_KEY",
    ("https://mcp.firecrawl.dev/v2/mcp", "firecrawl_api_key"): "FIRECRAWL_API_KEY",
}


def vendor_mcp_client(
    production: bool, environment: Mapping[str, str] | None = None
) -> McpServerClient:
    values = os.environ if environment is None else environment

    def resolve(tenant: TenantId, url: str, header: str, name: str) -> str | None:
        if str(tenant) != values.get("MC_VENDOR_MCP_TENANT") or header.lower() != "authorization":
            return None
        variable = _BINDINGS.get((url, name))
        token = values.get(variable) if variable else None
        return "Bearer " + token if token else None

    return McpServerClient(production, resolve)
