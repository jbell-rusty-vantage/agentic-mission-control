"""Model-facing child tools. The authenticated caller comes from its drive context."""

from typing import Any

from langchain.tools import ToolRuntime
from langchain_core.tools import StructuredTool

from .run_context import CURRENT_RUN


async def call(runtime: ToolRuntime, verb: str, **fields: Any) -> Any:
    broker = CURRENT_RUN.get().ctx.broker
    if broker is None or not runtime.tool_call_id:
        return {"error": "wrong_caller"}
    return await broker.invoke("", runtime.tool_call_id, verb, fields)


async def subagent_spawn(
    profile: str,
    name: str,
    objective: str,
    runtime: ToolRuntime,
    answer_form: str = "",
    guidance: str = "",
    boundaries: str = "",
) -> Any:
    """Start the named child with one roster profile, objective and answer requirements."""
    return await call(
        runtime,
        "spawn",
        profile=profile,
        name=name,
        objective=objective,
        answer_form=answer_form,
        guidance=guidance,
        boundaries=boundaries,
    )


async def subagent_wait(names: list[str], seconds: int, runtime: ToolRuntime) -> Any:
    """Wait for pending replies from the named children with a bounded timeout."""
    return await call(runtime, "wait", names=names, seconds=seconds)


async def subagent_send(name: str, message: str, runtime: ToolRuntime) -> Any:
    """Answer a child's question in its current conversation."""
    return await call(runtime, "send", name=name, message=message)


async def subagent_resume(name: str, message: str, runtime: ToolRuntime) -> Any:
    """Continue an idle or interrupted child on its original conversation thread."""
    return await call(runtime, "resume", name=name, message=message)


async def subagent_interrupt(name: str, runtime: ToolRuntime) -> Any:
    """Interrupt the named child's current exchange."""
    return await call(runtime, "interrupt", name=name)


async def subagent_status(names: list[str], runtime: ToolRuntime) -> Any:
    """Inspect selected child session states."""
    return await call(runtime, "status", names=names)


async def subagent_close(name: str, runtime: ToolRuntime) -> Any:
    """Close the named child's lifetime and free its slot."""
    return await call(runtime, "close", name=name)


async def subagent_ask_back(question: str) -> str:
    """Ask your caller a focused question. End this exchange until its answer arrives."""
    return question


def parent_tools() -> list[StructuredTool]:
    return [
        StructuredTool.from_function(coroutine=fn)
        for fn in (
            subagent_spawn,
            subagent_send,
            subagent_wait,
            subagent_status,
            subagent_interrupt,
            subagent_resume,
            subagent_close,
        )
    ]
