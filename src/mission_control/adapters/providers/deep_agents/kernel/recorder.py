"""Record complete model requests and paired tool operations."""

import asyncio
from time import monotonic
from typing import Any

from langchain.agents.middleware import AgentMiddleware, hook_config
from langchain.agents.middleware.types import AgentState, ModelRequest, ModelResponse
from langchain_core.messages import AIMessage
from langchain_core.messages.ai import UsageMetadata
from langgraph.config import get_config
from langgraph.runtime import Runtime

from mission_control.adapters.providers.deep_agents.fault_table import PASSING_FAULTS, status_of
from mission_control.adapters.providers.deep_agents.kernel.hook_types import (
    ModelHandler,
)
from mission_control.adapters.providers.deep_agents.kernel.model_response import response_facts
from mission_control.adapters.providers.deep_agents.run_context import CURRENT_RUN
from mission_control.application.ports.faults import ServiceUnavailable


class RecorderMiddleware(AgentMiddleware):
    async def awrap_model_call(
        self, request: ModelRequest[Any], handler: ModelHandler
    ) -> ModelResponse[Any]:
        run = CURRENT_RUN.get()
        prior = getattr(run.spec.native, "mc_prior_loop_messages", ())
        if prior:
            request = request.override(messages=[*prior, *request.messages])
        ctx = run.ctx
        step = get_config()["metadata"]["langgraph_step"]
        key = run.spec.session, "", step, 0
        run.disposition_turn = f"model:{step}:0"
        started = monotonic()
        await ctx.record.open(
            "model_call",
            key,
            facts={
                "namespace": "",
                "step": step,
                "ordinal": 0,
                "model": str(run.cfg.model.ref),
                "tools_hash": run.spec.tools_hash,
                "history_count": len(request.messages),
                "history_last": request.messages[-1].id if request.messages else None,
            },
        )
        pending = None
        for attempt in range(1, 4):
            try:
                response = await handler(request)
            except PASSING_FAULTS as exc:
                if pending is not None:
                    await ctx.record.close(
                        "provider_status",
                        pending[0],
                        facts={
                            "cleared": False,
                            "duration_ms": int((monotonic() - pending[1]) * 1000),
                        },
                    )
                delay = (1, 4, None)[attempt - 1]
                status_key = (run.spec.session, step, 0, attempt)
                pending = status_key, monotonic()
                await ctx.record.open(
                    "provider_status",
                    status_key,
                    facts={
                        "status": status_of(exc),
                        "try": attempt,
                        "error": type(exc).__name__,
                        "wait_s": delay,
                    },
                )
                await ctx.record.flush()
                if delay is None:
                    await ctx.record.close(
                        "provider_status",
                        status_key,
                        facts={
                            "cleared": False,
                            "duration_ms": int((monotonic() - pending[1]) * 1000),
                        },
                    )
                    await ctx.record.flush()
                    raise ServiceUnavailable("provider:deep_agents") from exc
                await asyncio.sleep(delay)
            else:
                if pending is not None:
                    await ctx.record.close(
                        "provider_status",
                        pending[0],
                        facts={
                            "cleared": True,
                            "duration_ms": int((monotonic() - pending[1]) * 1000),
                        },
                    )
                break
        msg = response.result[-1]
        if not isinstance(msg, AIMessage):
            raise ValueError("model hook has no AI message")
        usage: UsageMetadata = msg.usage_metadata or {
            "input_tokens": 0,
            "output_tokens": 0,
            "total_tokens": 0,
        }
        reason = msg.response_metadata.get("normalized_finish_reason")
        await ctx.record.close(
            "model_call",
            key,
            facts={
                "input_tokens": usage.get("input_tokens", 0),
                "output_tokens": usage.get("output_tokens", 0),
                "cache_read_tokens": usage.get("input_token_details", {}).get("cache_read", 0),
                "cache_write_tokens": usage.get("input_token_details", {}).get("cache_creation", 0),
                "reasoning_tokens": usage.get("output_token_details", {}).get("reasoning", 0),
                "tokens_by_source": {"model": usage.get("input_tokens", 0)},
                "finish_reason": reason,
                "usage_observed": msg.usage_metadata is not None,
                **response_facts(msg.response_metadata),
                "duration_ms": int((monotonic() - started) * 1000),
            },
        )
        if not msg.tool_calls:
            await ctx.record.open_and_close(
                "turn_ended",
                (run.spec.session, "", step),
                facts={
                    "namespace": "",
                    "step": step,
                    "usage": {
                        "input_tokens": usage.get("input_tokens", 0),
                        "output_tokens": usage.get("output_tokens", 0),
                        "cache_read_tokens": usage.get("input_token_details", {}).get(
                            "cache_read", 0
                        ),
                        "cache_write_tokens": usage.get("input_token_details", {}).get(
                            "cache_creation", 0
                        ),
                        "reasoning_tokens": usage.get("output_token_details", {}).get(
                            "reasoning", 0
                        ),
                    },
                },
            )
        # The package can durably publish the reply as a pending task write as soon as this
        # hook returns. Persist its exact usage and timing before that recovery boundary.
        await ctx.record.flush()
        return response

    @hook_config(can_jump_to=["end"])
    async def aafter_model(
        self, state: AgentState[Any], runtime: Runtime[Any]
    ) -> dict[str, Any] | None:
        message = state["messages"][-1]
        if message.response_metadata.get("normalized_finish_reason") == "length":
            if message.id:
                CURRENT_RUN.get().disposition_turn = message.id
            CURRENT_RUN.get().end = "cut_short"
            return {"jump_to": "end"}
        return None
