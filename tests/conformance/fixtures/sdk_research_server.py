"""Loopback release research sources. Only the selected reader serves its bulletin."""

import argparse
import json

from mcp.server.mcpserver import MCPServer

SDK_NAMES = ("Aster", "Birch", "Cedar")
SOURCES = {
    "read": (
        ("Aster", "AS-R17", "2.4", "stable", "The release note calls the retry API stable."),
        ("Aster", "AS-M04", "2.4", "preview", "The support matrix still lists retry as preview."),
        ("Birch", "BI-R09", "1.8", "stable", "Streaming is generally available."),
        ("Cedar", "CE-R12", "3.1", "preview", "The async client remains in preview."),
    ),
    "alternate": (
        ("Aster", "AS-R17", "2.4", "stable", "The release note calls the retry API stable."),
        ("Aster", "AS-M11", "2.4", "stable", "The corrected matrix confirms retry is stable."),
        ("Birch", "BI-R09", "1.8", "stable", "Streaming is generally available."),
        ("Cedar", "CE-R12", "3.1", "preview", "The async client remains in preview."),
    ),
}


def serve(role: str, port: int) -> None:
    server = MCPServer(f"release-{role}")

    if role == "search":

        @server.tool()
        def search(query: str) -> str:
            """Search the three-SDK release index for available documents."""
            return json.dumps(
                {
                    "query": query,
                    "results": [{"sdk": n, "collection": "releases"} for n in SDK_NAMES],
                }
            )

    elif role == "metrics":

        @server.tool()
        def lookup(query: str) -> str:
            """Look up package download metrics for the SDKs."""
            return json.dumps(
                {"query": query, "downloads": dict(zip(SDK_NAMES, (310, 290, 155), strict=True))}
            )

    else:

        @server.tool()
        def read(collection: str) -> str:
            """Read the release collection, preserving each document's source ID."""
            if collection != "releases":
                raise ValueError("Unknown collection")
            fields = ("sdk", "source_id", "version", "status", "claim")
            return json.dumps(
                {"documents": [dict(zip(fields, row, strict=True)) for row in SOURCES[role]]}
            )

    server.run("streamable-http", host="127.0.0.1", port=port, stateless_http=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("role", choices=("search", "read", "alternate", "metrics"))
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args()
    serve(args.role, args.port)
