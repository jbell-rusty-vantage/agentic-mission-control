"""Apply sealed catalog hook declarations inside the kernel's checks (08, 7.5)."""

import asyncio
from collections.abc import Mapping, Sequence
from typing import Any

from langchain.agents.middleware import AgentMiddleware
from langchain.agents.middleware.types import AgentState, ModelRequest, ModelResponse
from langchain_core.messages import AIMessage, ToolMessage
from langgraph.config import get_config
from langgraph.prebuilt.tool_node import ToolCallRequest
from langgraph.runtime import Runtime

from mission_control.adapters.providers.deep_agents.kernel.hook_types import (
    ModelHandler,
    ToolHandler,
    ToolResult,
)
from mission_control.adapters.providers.deep_agents.run_context import CURRENT_RUN
from mission_control.domain.agents.agent_configuration import ConfigHook
from mission_control.domain.agents.hook_rules import (
    HookDefect,
    HooksOutcome,
    HookSubject,
    run_hooks,
)
from mission_control.domain.agents.lifecycle_events import REFUSING_EVENTS, LifecycleEvent
from mission_control.domain.engine.canonical_json import write_canonical
from mission_control.domain.json_value import JsonValue
from mission_control.domain.record.entry_types import CatalogUse, Content, EntryActor


# Generic before_tool runs first. The matching pair below wraps the actual tool.
def _tool_events(
    request: ToolCallRequest, args: Mapping[str, JsonValue]
) -> tuple[LifecycleEvent, LifecycleEvent, str | None] | None:
    name = request.tool_call["name"]
    if name == "execute":
        command = args.get("command")
        return "before_shell", "after_shell", command if isinstance(command, str) else None
    if request.tool is not None and "mcp" in (request.tool.metadata or {}):
        return "before_mcp", "after_mcp", name
    if name in ("write_file", "edit_file", "delete"):
        path = args.get("file_path")
        return "before_file_edit", "after_file_edit", path if isinstance(path, str) else None
    return None


class CatalogHooksMiddleware(AgentMiddleware):
    def __init__(self, hooks: Sequence[ConfigHook]) -> None:
        self.hooks = tuple(hooks)
        self.bounds: dict[LifecycleEvent, int] = {}
        for hook in hooks:
            self.bounds[hook.on] = min(
                self.bounds.get(hook.on, hook.time_bound_seconds), hook.time_bound_seconds
            )

    async def _apply(
        self,
        scope: str,
        event: LifecycleEvent,
        subject: str | None = None,
        args: Mapping[str, JsonValue] | None = None,
    ) -> HooksOutcome:
        bound = self.bounds.get(event)
        if bound is None:
            return HooksOutcome(False, None, args, ())
        run = CURRENT_RUN.get()
        try:
            async with asyncio.timeout(bound):
                outcome = await asyncio.to_thread(
                    run_hooks, self.hooks, HookSubject(event, subject, args)
                )
        except HookDefect:
            raise
        except Exception as error:
            reason = f"Catalog hook at {event} failed: {type(error).__name__}."
            if event in REFUSING_EVENTS:
                return HooksOutcome(True, reason, args, ())
            kind = "uncertain"
            await run.ctx.record.open_and_close(
                "fault",
                (
                    run.spec.session,
                    f"{scope}/{event}",
                    get_config()["metadata"]["langgraph_step"],
                    kind,
                ),
                facts={"kind": kind, "code": None, "reason": reason},
            )
            return HooksOutcome(False, None, args, ())
        for entry in outcome.runs:
            await run.ctx.record.open_and_close(
                "hook_ran",
                (scope, event, entry.hook, entry.index),
                facts={
                    "scope": scope,
                    "index": entry.index,
                    "event": event,
                    "hook": entry.hook,
                    "outcome": entry.outcome,
                    "subject": subject[:1000] if subject is not None else None,
                    "reason": entry.reason,
                },
                body=Content(
                    write_canonical({"before": entry.before, "after": entry.after}),
                    "application/json",
                ),
                actor=EntryActor("hook", entry.hook),
                uses=(CatalogUse(entry.hook, entry.hash),),
            )
        return outcome

    async def abefore_agent(self, state: AgentState[Any], runtime: Runtime[Any]) -> None:
        run = CURRENT_RUN.get()
        if run.first_input:
            await self._apply(f"{run.spec.unit.attempt}/{run.spec.session}", "before_session")

    async def awrap_model_call(
        self, request: ModelRequest[Any], handler: ModelHandler
    ) -> ModelResponse[Any]:
        run = CURRENT_RUN.get()
        # Recorder uses an empty namespace and ordinal zero for this model call.
        step = get_config()["metadata"]["langgraph_step"]
        scope = f"{run.spec.session}//{step}/0"
        model = str(run.cfg.model.ref)
        await self._apply(scope, "before_model", model)
        reply = await handler(request)
        await self._apply(scope, "after_model", model)
        if (
            reply.result
            and isinstance(reply.result[-1], AIMessage)
            and not reply.result[-1].tool_calls
        ):
            await self._apply(scope, "after_turn")
        return reply

    async def awrap_tool_call(self, request: ToolCallRequest, handler: ToolHandler) -> ToolResult:
        call = request.tool_call
        name = call["name"]
        if name == "submit_output":
            return await handler(request)
        scope = call["id"]
        if not scope:
            raise HookDefect("catalog hook needs a tool call id")
        args = call["args"]
        outcome = await self._apply(scope, "before_tool", name, args)
        events = _tool_events(request, outcome.arguments if outcome.arguments is not None else args)
        if not outcome.refused and events is not None:
            before, _, subject = events
            outcome = await self._apply(scope, before, subject, outcome.arguments)
        if outcome.refused:
            return ToolMessage(
                content=outcome.text or "", tool_call_id=scope, name=name, status="error"
            )
        if outcome.arguments is not None and outcome.arguments is not args:
            request = request.override(tool_call={**call, "args": dict(outcome.arguments)})
        try:
            result = await handler(request)
        except asyncio.CancelledError:
            raise
        except Exception:
            await self._after_tool(request, scope)
            raise
        await self._after_tool(request, scope)
        if request.tool_call["args"] != args:
            messages = (
                [result]
                if isinstance(result, ToolMessage)
                else result.update.get("messages", [])
                if isinstance(result.update, dict)
                else []
            )
            for message in messages:
                if isinstance(message, ToolMessage) and message.tool_call_id == scope:
                    message.response_metadata["mc_effective_arguments"] = request.tool_call["args"]
        return result

    async def _after_tool(self, request: ToolCallRequest, scope: str) -> None:
        call = request.tool_call
        events = _tool_events(request, call["args"])
        if events is not None:
            _, after, subject = events
            await self._apply(scope, after, subject, call["args"])
        await self._apply(scope, "after_tool", call["name"], call["args"])
