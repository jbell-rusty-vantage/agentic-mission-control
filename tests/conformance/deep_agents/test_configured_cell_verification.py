"""Deliberate regressions the release qualification must detect."""

import json

import pytest
from langchain.agents.middleware.types import ToolCallRequest
from tests.conformance.deep_agents import configured_cells


def test_changed_live_tool_reply_fails_verification():
    cell = "mcp_servers"
    path = configured_cells.SUITES / cell / "session.json"
    live = json.loads(path.read_bytes())["sessions"]
    live["loopback_call"]["model_requests"][-1][-1]["content"] = "unrelated reply"
    with pytest.raises(AssertionError, match=cell):
        configured_cells.publish(cell, live, False)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "cell", ["hook_at_before_tool", "hook_at_before_mcp", "hook_at_before_file_edit"]
)
async def test_ignored_dispatch_rewrite_fails_qualification(cell, monkeypatch):
    monkeypatch.setattr(ToolCallRequest, "override", lambda self, **kwargs: self)
    with pytest.raises(AssertionError):
        await configured_cells.qualify(only=cell)
