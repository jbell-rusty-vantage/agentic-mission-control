"""A loopback MCP fixture whose switch changes its served list between probes."""

import argparse
import asyncio
from pathlib import Path

from mcp import Tool
from mcp.server.mcpserver import MCPServer


def serve(port: int, switch: Path) -> None:
    class FixtureServer(MCPServer):
        async def list_tools(self) -> list[Tool]:
            tools = await super().list_tools()
            extra = await asyncio.to_thread(switch.exists)
            return [tool for tool in tools if tool.name == "lookup" or extra]

    server = FixtureServer("catalog-fixture")

    @server.tool()
    def lookup(query: str) -> str:
        """Look up a fixture query."""
        return f"fixture: {query}"

    @server.tool()
    def lookup_more(query: str) -> str:
        """Look up another fixture query."""
        if not switch.exists():
            raise ValueError("lookup_more is unavailable")
        return f"fixture: {query}"

    server.run("streamable-http", host="127.0.0.1", port=port, stateless_http=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--switch", type=Path, required=True)
    args = parser.parse_args()
    serve(args.port, args.switch)
