"""Support for the loopback, catalog-authored SDK research acceptance fixture."""

import asyncio
import json
import subprocess
import sys
from contextlib import ExitStack, contextmanager
from pathlib import Path
from time import monotonic, sleep
from uuid import UUID

from mission_control.adapters.mcp.mcp_server_client import McpServerClient
from mission_control.domain.agents.remote_definitions import ProbeFailed
from mission_control.domain.surface.edge_types import TenantId

SERVICES = (
    ("search", 8792, "search"),
    ("read", 8793, "read"),
    ("alternate", 8794, "read"),
    ("metrics", 8795, "lookup"),
)


@contextmanager
def sources(root):
    script = root / "tests/conformance/fixtures/sdk_research_server.py"
    with ExitStack() as stack:
        processes = []
        for role, port, tool in SERVICES:
            process = subprocess.Popen(
                [sys.executable, "-I", str(script), role, "--port", str(port)]
            )
            stack.callback(stop, process)
            processes.append((process, port, tool))
        for process, port, tool in processes:
            wait_for_tool(process, port, tool)
        yield


def stop(process):
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=10)


def wait_for_tool(process, port, tool):
    deadline = monotonic() + 20
    while monotonic() < deadline:
        assert process.poll() is None, f"fixture on port {port} exited"
        try:
            listing = asyncio.run(
                asyncio.wait_for(
                    McpServerClient(False).served(
                        TenantId(UUID(int=0)), f"http://127.0.0.1:{port}/mcp", {}
                    ),
                    max(0, deadline - monotonic()),
                )
            )
        except ProbeFailed:
            sleep(0.1)
        else:
            assert [entry.name for entry in listing] == [tool]
            return
    raise AssertionError(f"fixture on port {port} did not serve {tool}")


def seed(directory: Path, command):
    files = sorted((directory / "items").glob("*/*.yaml"))
    first = [command("catalog", "put", path) for path in files]
    assert first
    retired = command("catalog", "revoke", "--ref", "skill:release-archive@1")
    generation = retired["generation"]
    for path, saved in zip(files, first, strict=True):
        repeat = command("catalog", "put", path)
        assert repeat["ref"] == saved["ref"] and repeat["hash"] == saved["hash"]
        assert not repeat["created"] and repeat["generation"] == generation
    assert command("catalog", "show", "--ref", "skill:release-archive@1")["state"] == "revoked"
    return generation


def assert_research_configuration(plan, cfg, locked):
    (server,) = cfg["mcp_servers"]
    assert server["ref"] == "mcp_server:release-reader@1"
    assert server["tools"] == [t["name"] for t in server["definitions"]] == ["read"]
    assert cfg["skills"][0]["ref"] == "skill:conflict-report@1"
    assert cfg["instruction_sections"][0]["ref"] == "instruction_part:source-evidence@1"
    assert cfg["model"]["ref"] == "model:release-worker@1"
    assert cfg["hooks"][0]["ref"] == "hook:protect-releases@1"
    assert [f["key"] for f in cfg["features"]] == ["todo_list", "model_call_limit"]
    profiles = [
        ("agent_profile", "agent_profile:release-research@1"),
        ("harness_profile", "harness_profile:release-worker@1"),
    ]
    assert cfg["profiles"] == [
        {"layer": layer, "ref": ref, "hash": locked[ref]} for layer, ref in profiles
    ]
    assert (
        cfg["set_by"].items()
        >= {
            "capabilities": "stage",
            "hooks": "agent_profile",
            "model": "agent_profile",
            "provider": "harness_profile",
            "transfer.profile": "workflow",
        }.items()
    )
    for item in [server, cfg["model"], *cfg["skills"], *cfg["hooks"]]:
        assert item["hash"] == locked[item["ref"]]
    (report,) = [output for output in cfg["outputs"] if output["name"] == "report"]
    assert report["schema"]["ref"] == "schema:release-report@1"
    assert "127.0.0.1" in json.dumps(plan["leaves"])
    assert "Source documents are read-only." in json.dumps(plan["rules_and_hooks"])
