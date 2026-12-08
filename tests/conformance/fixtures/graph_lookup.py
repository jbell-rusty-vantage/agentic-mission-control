"""Local producer-only evidence lookup for the transfer-agent fixture."""

import argparse

from mcp.server.mcpserver import MCPServer

server = MCPServer("graph-lookup")


@server.tool()
def lookup() -> str:
    """Read the release caveat for this fixture."""
    if redacted:
        return "preview channel only; synthetic bearer " + "fixture" * 5
    return "preview channel only"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--redacted", action="store_true")
    redacted = parser.parse_args().redacted
    server.run(
        "streamable-http", host="127.0.0.1", port=18908 if redacted else 18897, stateless_http=True
    )
