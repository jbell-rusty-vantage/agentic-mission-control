"""The canonical pin, its inverse and the production IP gate (08 section 18.4)."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, call

import pytest
import yaml

from mission_control.domain.agents.remote_definitions import (
    canonical_definitions,
    compare_definitions,
    definitions_hash,
    lock_definitions,
    public_address,
    read_lock_definitions,
)
from mission_control.domain.catalog.catalog_items import ToolDefinition

CASES = yaml.safe_load((Path(__file__).parent / "cases/definitions.yaml").read_bytes())


def test_canonical_pin():
    tools = tuple(ToolDefinition(**row) for row in CASES["tools"])
    assert canonical_definitions(tools) == CASES["canonical"].encode()
    assert definitions_hash(tools) == definitions_hash(tools[::-1]) == CASES["digest"]
    lock = lock_definitions(tools)
    assert read_lock_definitions(lock) == tools[::-1]
    with pytest.raises(ValueError):
        read_lock_definitions({**lock, "hash": "sha256:" + "0" * 64})


@pytest.mark.parametrize(("address", "allowed"), CASES["addresses"])
def test_public_address(address, allowed):
    assert public_address(address) is allowed


async def test_probe_reads_every_page_and_checks_the_complete_definitions(monkeypatch):
    from mission_control.adapters.mcp import mcp_server_client
    from mission_control.domain.agents.remote_definitions import ProbeFailed
    from mission_control.domain.catalog.catalog_items import (
        MAX_TOOL_DESCRIPTION,
        ItemRefused,
        read_item_file,
        with_definitions,
    )
    from mission_control.domain.catalog.item_bodies import validate_body

    tool = SimpleNamespace(name="lookup", description="Find a row", input_schema={})
    pages = [
        SimpleNamespace(tools=[tool], next_cursor="more"),
        SimpleNamespace(tools=[tool], next_cursor=None),
    ]
    client = AsyncMock()
    listed = client.__aenter__.return_value.list_tools
    listed.side_effect = pages
    monkeypatch.setattr(mcp_server_client, "Client", lambda *args, **kwargs: client)
    probe = mcp_server_client.McpServerClient(production=False)
    definitions = await probe.served("tenant", "http://localhost/mcp", {})
    assert listed.await_args_list == [call(cursor=None), call(cursor="more")]
    file = read_item_file(
        b'ref: mcp_server:test@1\nbody: {transport: http, url: "http://localhost/mcp"}'
    )
    with pytest.raises(ItemRefused) as refused:
        validate_body(with_definitions(file, definitions), False)
    assert (refused.value.code, refused.value.reason) == ("ITEM_BODY_INVALID", "tool_name")

    tool.description = "x" * (MAX_TOOL_DESCRIPTION + 1)
    listed.side_effect = pages
    with pytest.raises(ProbeFailed) as invalid:
        await probe.served("tenant", "http://localhost/mcp", {})
    assert invalid.value.reason == "not_mcp"


@pytest.mark.parametrize("case", CASES["comparisons"], ids=lambda case: case["case"])
def test_compare_definitions(case):
    examples = {key: ToolDefinition(**value) for key, value in CASES["definitions"].items()}
    actual = compare_definitions(
        [examples[key] for key in case["pinned"]],
        [examples[key] for key in case["served"]],
    )
    for field in ("added", "removed", "changed"):
        assert getattr(actual, field) == tuple(case.get(field, []))
    assert actual.empty == (not any(case.get(field) for field in ("added", "removed", "changed")))


@pytest.mark.parametrize("case", CASES["tool_results"], ids=lambda case: case["case"])
async def test_remote_tool_result(monkeypatch, case):
    from mcp.types import CallToolResult

    from mission_control.adapters.mcp import mcp_server_client

    connection = AsyncMock()
    call_tool = connection.__aenter__.return_value.call_tool
    call_tool.return_value = CallToolResult.model_validate(case["wire"])
    monkeypatch.setattr(mcp_server_client, "Client", lambda *args, **kwargs: connection)
    adapter = mcp_server_client.McpServerClient(production=False)
    result = await adapter.call("tenant", "http://localhost/mcp", {}, "lookup", {"q": "x"})
    call_tool.assert_awaited_once_with("lookup", {"q": "x"})
    assert (result.text, result.is_error) == (case["text"], case["wire"]["isError"])


async def test_call_rejects_loopback_in_production():
    from mission_control.adapters.mcp.mcp_server_client import McpServerClient
    from mission_control.domain.agents.remote_definitions import ProbeFailed

    with pytest.raises(ProbeFailed) as refused:
        await McpServerClient(production=True).call(
            "tenant", "http://127.0.0.1/mcp", {}, "lookup", {}
        )
    assert refused.value.reason == "private_host"


async def test_production_mcp_ignores_environment_transport(monkeypatch):
    from mission_control.adapters.mcp import mcp_server_client

    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.invalid:8080")
    monkeypatch.setenv("SSL_CERT_FILE", "ambient-cert-does-not-exist.pem")
    clients = []

    def capture_transport(url, *, http_client):
        clients.append(http_client)
        return object()

    monkeypatch.setattr(mcp_server_client, "streamable_http_client", capture_transport)
    client = AsyncMock()
    client.__aenter__.return_value.list_tools.return_value = SimpleNamespace(
        tools=[], next_cursor=None
    )
    client.__aenter__.return_value.call_tool.return_value = SimpleNamespace(
        content=[], is_error=False
    )
    monkeypatch.setattr(mcp_server_client, "Client", lambda *args, **kwargs: client)
    adapter = mcp_server_client.McpServerClient(production=True)
    url = "https://1.1.1.1/mcp"
    await adapter.served("tenant", url, {})
    await adapter.call("tenant", url, {}, "lookup", {})
    assert len(clients) == 2
    assert all(not client.trust_env for client in clients)
