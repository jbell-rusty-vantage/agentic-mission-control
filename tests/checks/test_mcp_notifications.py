"""Defect: an inbound MCP notification invokes an act or records a wake."""

import json
from unittest.mock import AsyncMock

import pytest
from starlette.requests import Request
from tests.support.bound_operations import bind_table_operations

from mission_control.interfaces.mcp.mcp_binder import McpBinder


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["notifications/initialized", "tools/call"])
async def test_notifications_acknowledge_without_invoking_an_operation(method):
    dispatcher = AsyncMock()
    dispatcher.authenticate.return_value = ("request-id", object())
    binder = McpBinder(dispatcher, bind_table_operations((), "dev", ()))
    body = json.dumps({"jsonrpc": "2.0", "method": method, "params": {"name": "submit"}}).encode()
    request = Request(
        {"type": "http", "method": "POST", "headers": []},
        AsyncMock(return_value={"type": "http.request", "body": body}),
    )

    reply = await binder.handle(request)
    assert reply.status_code == 202 and reply.body == b""
    dispatcher.authenticate.assert_awaited_once()
    dispatcher.dispatch_with_retry.assert_not_called()
