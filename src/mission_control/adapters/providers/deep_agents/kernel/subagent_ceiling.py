from langchain.agents.middleware import AgentMiddleware
from langgraph.prebuilt.tool_node import ToolCallRequest

from mission_control.adapters.providers.deep_agents.kernel.hook_types import ToolHandler, ToolResult


class SubagentCeilingMiddleware(AgentMiddleware):
    """Step two has no gated tool classes or roster entries."""

    async def awrap_tool_call(self, request: ToolCallRequest, handler: ToolHandler) -> ToolResult:
        return await handler(request)
