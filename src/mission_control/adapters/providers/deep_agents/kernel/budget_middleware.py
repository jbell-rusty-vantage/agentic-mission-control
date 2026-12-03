from typing import Any

from langchain.agents.middleware import AgentMiddleware
from langchain.agents.middleware.types import ModelRequest, ModelResponse
from langchain_core.messages import AIMessage
from langchain_core.messages.ai import UsageMetadata
from langgraph.config import get_config

from mission_control.adapters.providers.deep_agents.kernel.hook_types import (
    ModelHandler,
)
from mission_control.adapters.providers.deep_agents.run_context import CURRENT_RUN


class BudgetMiddleware(AgentMiddleware):
    async def awrap_model_call(
        self, request: ModelRequest[Any], handler: ModelHandler
    ) -> ModelResponse[Any]:
        response = await handler(request)
        run = CURRENT_RUN.get()
        step = get_config()["metadata"]["langgraph_step"]
        reply = response.result[-1]
        if not isinstance(reply, AIMessage):
            raise ValueError("model response lacks an AI message")
        usage: UsageMetadata = reply.usage_metadata or {
            "input_tokens": 0,
            "output_tokens": 0,
            "total_tokens": 0,
        }
        await run.ctx.budget.settle(
            (run.spec.session, "", step, 0), {k: v for k, v in usage.items() if type(v) is int}
        )
        return response
