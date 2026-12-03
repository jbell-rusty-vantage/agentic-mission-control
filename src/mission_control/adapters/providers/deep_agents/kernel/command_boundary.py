from typing import Any

from langchain.agents.middleware import AgentMiddleware
from langchain.agents.middleware.types import AgentState
from langgraph.runtime import Runtime

from mission_control.adapters.providers.deep_agents.run_context import CURRENT_RUN


class CommandBoundaryMiddleware(AgentMiddleware):
    async def abefore_model(
        self, state: AgentState[Any], runtime: Runtime[Any]
    ) -> dict[str, Any] | None:
        run = CURRENT_RUN.get()
        boundary = await run.ctx.mailbox.at_boundary()
        if boundary.run != "active":
            run.control.request_drain("paused")
        return None
