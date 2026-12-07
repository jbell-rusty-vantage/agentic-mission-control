"""Read the actual release-research tool schemas without invoking vendor tools."""

import argparse
import asyncio
import json
from pathlib import Path
from uuid import UUID

from mission_control.bootstrap.vendor_mcp import vendor_mcp_client
from mission_control.domain.agents.remote_definitions import ProbeFailed, definitions_hash
from mission_control.domain.catalog.catalog_items import (
    ItemRefused,
    read_item_file,
    with_definitions,
)
from mission_control.domain.catalog.item_bodies import validate_body
from mission_control.domain.surface.edge_types import TenantId

SERVER_ITEMS = Path(__file__).resolve().parents[2] / "deployments/live-research/items/mcp_server"
SERVERS = {
    "tavily": ("https://mcp.tavily.com/mcp/", "tavily_search_key", "tavily_search"),
    "firecrawl": ("https://mcp.firecrawl.dev/v2/mcp", "firecrawl_scrape_key", "firecrawl_scrape"),
}


async def inventory(tenant):
    client = vendor_mcp_client(True)
    report = {}
    for vendor, (url, secret, tool_name) in SERVERS.items():
        try:
            tools = await client.served(tenant, url, {"Authorization": secret})
            item = read_item_file((SERVER_ITEMS / f"{vendor}@1.yaml").read_bytes())
            validate_body(with_definitions(item, tools), production=True)
            tool = next((entry for entry in tools if entry.name == tool_name), None)
            report[vendor] = {
                "url": url,
                "definitions_hash": definitions_hash(tools),
                "count": len(tools),
                "tool": tool.name if tool else None,
                "input_schema": tool.input_schema if tool else None,
            }
        except ProbeFailed as error:
            report[vendor] = {"url": url, "error": error.reason}
        except ItemRefused as error:
            report[vendor] = {"url": url, "error": error.code, "reason": error.reason}
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant", required=True, type=UUID)
    result = asyncio.run(inventory(TenantId(parser.parse_args().tenant)))
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if all(row.get("tool") for row in result.values()) else 1)
