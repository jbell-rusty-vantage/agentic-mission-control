"""Apply a requested window step only to future calls, preserving stored history."""

from collections.abc import Sequence
from typing import Any, NotRequired, cast

from langchain.agents.middleware import AgentMiddleware
from langchain.agents.middleware.types import (
    AgentState,
    ExtendedModelResponse,
    ModelRequest,
    ModelResponse,
)
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langgraph.types import Command

from mission_control.adapters.providers.deep_agents.kernel.hook_types import (
    ModelHandler,
)
from mission_control.adapters.providers.deep_agents.run_context import CURRENT_RUN, RunContext
from mission_control.application.ports.provider_port import KeepBlock, KeepResult, ProviderRefused
from mission_control.domain.surface.edge_types import TenantId


class WindowState(AgentState):
    _mc_window: NotRequired[dict[str, str]]


def count_text(text: str) -> int:
    return (len(text) + 3) // 4


async def compact(
    run: RunContext, messages: Sequence[BaseMessage], block: KeepBlock
) -> tuple[dict[str, str], KeepResult]:
    documents = [message.model_dump(mode="json") for message in messages]
    cut = await run.ctx.keeper.cut(documents)
    index = next(i for i, m in enumerate(messages) if m.id == cut)
    summary = await run.ctx.keeper.summarize(documents[:index])
    tenant = TenantId(run.spec.unit.tenant)
    mark = {
        "cut": cut,
        "summary": await run.custody.put(tenant, summary.encode(), "text/plain"),
        "block": await run.custody.put(tenant, block.text.encode(), "text/plain"),
    }
    total = sum(count_text(str(m.text)) for m in messages)
    tail = sum(count_text(str(m.text)) for m in messages[index:])
    result = KeepResult(
        "compact",
        {"model": total},
        {"model": tail + count_text(summary) + count_text(block.text)},
        None,
    )
    return mark, result


class KeeperSlotMiddleware(AgentMiddleware):
    state_schema = WindowState

    @property
    def name(self) -> str:
        return "SummarizationMiddleware"

    async def awrap_model_call(
        self, request: ModelRequest[Any], handler: ModelHandler
    ) -> ModelResponse[Any] | ExtendedModelResponse[Any]:
        run = CURRENT_RUN.get()
        mark = cast(WindowState, request.state).get("_mc_window")
        history = request.messages
        if mark:
            start = next(i for i, m in enumerate(history) if m.id == mark["cut"])
            summary = await run.custody.get(TenantId(run.spec.unit.tenant), mark["summary"])
            block = await run.custody.get(TenantId(run.spec.unit.tenant), mark["block"])
            request = request.override(
                messages=[
                    HumanMessage(content=summary.decode()),
                    HumanMessage(content=block.decode()),
                    *history[start:],
                ]
            )
        response = await handler(request)
        reply = response.result[-1]
        if not isinstance(reply, AIMessage):
            raise ValueError("model response lacks an AI message")
        ask = await run.ctx.keeper.after_call(
            {k: v for k, v in (reply.usage_metadata or {}).items() if type(v) is int}
        )
        if ask is None:
            return response
        if ask.step == "relay":
            run.control.request_drain("relay")
            return response
        if ask.step == "clear":
            raise ProviderRefused("STEP_ABSENT", "clear")
        if ask.block is None:
            raise ValueError("compact requires a keep block")
        run.window, _ = await compact(run, history, ask.block)
        return ExtendedModelResponse(response, Command(update={"_mc_window": run.window}))
