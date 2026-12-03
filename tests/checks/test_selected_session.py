"""Defect: a continued named selection could rewind and report the wrong interrupt."""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.types import Command, interrupt
from tests.conformance.providers.test_scripted_submission import case

from mission_control.adapters.postgres.wrappers import reads
from mission_control.adapters.providers.deep_agents.checkpoint_store import config_for
from mission_control.application.ports.provider_port import PointHandle


async def exercise_selection(adapter, spec, ctx):
    saver = spec.native.checkpointer
    thread = spec.ref.handle["thread_id"]
    config = config_for(thread)
    opening = f"mc:opening:{spec.unit.attempt}:{spec.session}"

    def model(state):
        return {
            "messages": [
                AIMessage(
                    content="Approve the submission.",
                    id="reply",
                    tool_calls=[{"name": "submit_output", "id": "call", "args": {}}],
                )
            ]
        }

    def tools(state):
        approval = interrupt("please approve")
        return {"messages": [ToolMessage(content=str(approval), tool_call_id="call")]}

    builder = StateGraph(MessagesState)
    builder.add_node("model", model)
    builder.add_node("tools", tools)
    builder.add_edge(START, "model")
    builder.add_edge("model", "tools")
    builder.add_edge("tools", END)
    graph = builder.compile(checkpointer=saver)
    graph.mc_model = None
    graph.mc_config = spec.native.mc_config
    spec = replace(spec, native=graph)

    await saver.claim((1, 1), thread_id=thread)
    await graph.ainvoke(
        {"messages": [HumanMessage(content="hello", id=opening)]}, config, durability="sync"
    )
    await graph.ainvoke(Command(resume={"ok": True}), config, durability="sync")
    terminal = await graph.aget_state(config)
    assert not terminal.next and not terminal.interrupts
    history = [s async for s in graph.aget_state_history(config)]
    (before_model,) = [s for s in history if s.next == ("model",)]
    point = PointHandle("provider_checkpoint", before_model.config["configurable"], None)
    assert point.handle != terminal.config["configurable"]

    selected = await adapter.resume_at(spec, point, fork=False)
    ctx.driver, ctx.release = (2, 1), None
    waiting = await adapter.drive(selected, spec, ctx)
    assert (waiting.kind, waiting.wait_id) == ("waiting", "please approve")
    assert waiting.point.handle not in (point.handle, terminal.config["configurable"])

    ctx.driver, ctx.release = (3, 1), {"ok": True}
    ended = await adapter.drive(selected, spec, ctx)
    assert ended.kind == "ended" and ended.wait_id is None
    assert ended.point.handle != waiting.point.handle
    ctx.driver, ctx.release = (4, 1), None
    repeat = await adapter.drive(selected, spec, ctx)
    assert repeat == ended

    fresh = await adapter.resume_at(spec, point, fork=False)
    assert fresh.handle["selection_id"] != selected.handle["selection_id"]
    assert fresh.handle["checkpoint_id"] == selected.handle["checkpoint_id"]
    ctx.driver = (5, 1)
    replay = await adapter.drive(fresh, spec, ctx)
    assert (replay.kind, replay.wait_id) == ("waiting", "please approve")
    assert replay.point.handle not in (waiting.point.handle, ended.point.handle)
    ctx.driver = (6, 1)
    assert await adapter.drive(selected, spec, ctx) == ended
    ctx.driver = (7, 1)
    assert await adapter.drive(fresh, spec, ctx) == replay
    # An activity that started on the older adapter persisted a drive-number marker.
    # Its serialized ref contains only the original point.
    legacy = replace(selected, handle=dict(point.handle))
    origin = point.handle["checkpoint_id"]
    old_config = config_for(thread, checkpoint=origin)
    old_config["metadata"] = {"mc_resume_selection": f"8:{thread}::{origin}"}
    await saver.claim((8, 1), thread_id=thread)
    await graph.ainvoke(None, old_config, durability="sync")
    old_wait = await graph.aget_state(config)
    assert old_wait.interrupts and old_wait.config["configurable"]["checkpoint_id"] != origin
    ctx.driver = (8, 2)
    retried = await adapter.drive(legacy, spec, ctx)
    assert (retried.kind, retried.wait_id) == ("waiting", "please approve")
    assert retried.point.handle == old_wait.config["configurable"]
    return [point.handle, waiting.point.handle, ended.point.handle, replay.point.handle]


async def test_named_selection_continues_and_a_fresh_selection_restarts(monkeypatch):
    sample = case([])
    sample.store.pool = object()
    sample.rows.newest_fault = AsyncMock(return_value=None)

    spec = await sample.adapter.materialize(sample.cfg, sample.comp, None, sample.unit, 1)
    owner = SimpleNamespace(
        tenant_id=spec.unit.tenant,
        run_id=spec.unit.run_id,
        unit_address=spec.unit.address,
        attempt=spec.unit.attempt,
        session=spec.session,
    )
    monkeypatch.setattr(reads, "provider_checkpoint_get", AsyncMock(return_value=[owner]))
    await exercise_selection(sample.adapter, spec, sample.ctx)
