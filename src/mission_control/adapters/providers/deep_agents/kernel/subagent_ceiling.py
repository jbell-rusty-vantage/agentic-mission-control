"""Hold one native child slot across the package's actual task tool dispatch."""

from dataclasses import replace
from typing import Any, cast

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import ToolMessage
from langgraph.prebuilt.tool_node import ToolCallRequest

from mission_control.adapters.providers.deep_agents.child_graph import child_opening
from mission_control.adapters.providers.deep_agents.kernel.hook_types import ToolHandler, ToolResult
from mission_control.adapters.providers.deep_agents.run_context import CURRENT_RUN
from mission_control.domain.engine.canonical_json import hash_canonical


class SubagentCeilingMiddleware(AgentMiddleware):
    async def awrap_tool_call(self, request: ToolCallRequest, handler: ToolHandler) -> ToolResult:
        run = CURRENT_RUN.get()
        broker = getattr(run.ctx, "broker", None)
        if broker is None:
            return await self._dispatch(request, handler)
        async with broker.tool_slot(request.tool_call["name"] == "subagent_wait"):
            return await self._dispatch(request, handler)

    async def _dispatch(self, request: ToolCallRequest, handler: ToolHandler) -> ToolResult:
        if request.tool_call["name"] != "task":
            return await handler(request)
        parent = CURRENT_RUN.get()
        broker = parent.ctx.broker
        call_id = str(request.tool_call["id"])
        args = request.tool_call["args"]
        profile = args.get("subagent_type", "")
        children = cast(Any, parent.spec.native).mc_children
        if broker is None or profile not in children:
            return ToolMessage(content="SUBAGENT_UNKNOWN", tool_call_id=call_id)
        reservation = await broker.invoke(
            "",
            call_id,
            "native_spawn",
            {
                "profile": profile,
                "name": profile,
                "objective": args.get("description", ""),
            },
        )
        if "error" in reservation:
            return ToolMessage(content=reservation["error"], tool_call_id=call_id)
        name = reservation["name"]
        cfg, graph = children[profile]
        ctx = broker.scope(name, cfg)
        ctx.record.patterns = parent.ctx.record.patterns
        spec = replace(
            parent.spec,
            unit=replace(parent.spec.unit, address=reservation["address"]),
            native=graph,
            tools_hash=hash_canonical(cfg),
        )
        token = CURRENT_RUN.set(
            replace(
                parent,
                ctx=ctx,
                cfg=cfg,
                spec=spec,
                window=None,
                workspace_generation=reservation["thread_id"],
                notebook_epoch=None,
                notebook=None,
                delivery_checked=True,
            )
        )
        try:
            description = await child_opening(
                ctx, cfg, name, f"mc:child:{name}:1", args.get("description", "")
            )
            call = request.tool_call.copy()
            call["args"] = {**args, "description": description}
            result = await handler(request.override(tool_call=call))
            if isinstance(result, ToolMessage):
                msg = result
            elif isinstance(result.update, dict):
                msg = result.update["messages"][-1]
            else:
                raise ValueError("Native task finished without a recorded reply")

            text = str(msg.text)
            await broker.invoke(
                name, call_id + "/report", "report", {"name": name, "exchange": 1, "text": text}
            )
            return result
        except Exception as error:
            await broker.invoke(
                name,
                call_id + "/fault",
                "fault",
                {"name": name, "exchange": 1, "text": type(error).__name__},
            )
            raise
        finally:
            CURRENT_RUN.reset(token)
            await ctx.record.flush()
