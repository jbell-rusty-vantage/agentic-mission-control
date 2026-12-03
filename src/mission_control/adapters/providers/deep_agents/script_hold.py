"""Deterministic observation points for scripted conformance walks."""

import asyncio
from pathlib import Path
from typing import Any

from langchain.agents.middleware import AgentMiddleware
from langchain.agents.middleware.types import ModelRequest, ModelResponse
from langgraph.prebuilt.tool_node import ToolCallRequest

from mission_control.adapters.providers.deep_agents.kernel.hook_types import (
    ModelHandler,
    ToolHandler,
    ToolResult,
)

from .scripted_model import Hold, ScriptedChatModel


async def wait_for_hold(
    directory: str | None, hold: Hold | None, at: str, tool: str | None = None
) -> None:
    if directory is None or hold is None or hold.at != at or hold.tool != tool:
        return
    root = Path(directory)
    (root / (hold.name + ".reached")).touch()
    release = root / (hold.name + ".release")
    while not release.exists():  # noqa: ASYNC110 -- another process writes the file
        await asyncio.sleep(0.1)


class ScriptHoldMiddleware(AgentMiddleware):
    def __init__(self, model: ScriptedChatModel) -> None:
        self.model = model

    async def awrap_model_call(
        self, request: ModelRequest[Any], handler: ModelHandler
    ) -> ModelResponse[Any]:
        _, reply = self.model.reply(request.messages)
        await wait_for_hold(self.model.hold_dir, reply.hold, "before_model")
        answer = await handler(request)
        await wait_for_hold(self.model.hold_dir, reply.hold, "after_model")
        return answer

    async def awrap_tool_call(self, request: ToolCallRequest, handler: ToolHandler) -> ToolResult:
        call = request.tool_call
        call_id = call["id"]
        if call_id is None:
            raise ValueError("a scripted tool call must have an id")
        number = int(call_id.split("_")[1])
        hold = self.model.reply_at(number).hold
        await wait_for_hold(self.model.hold_dir, hold, "before_tool", call["name"])
        answer = await handler(request)
        await wait_for_hold(self.model.hold_dir, hold, "after_tool", call["name"])
        return answer
