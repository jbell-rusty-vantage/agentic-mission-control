"""The canonical pin, its inverse and the production IP gate (08 section 18.4)."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, call

import pytest
import yaml

from mission_control.domain.agents.remote_definitions import (
    canonical_definitions,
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
