"""Pinned graph recovery between task persistence and the next checkpoint commit."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.graph import END, START, MessagesState, StateGraph
from tests.conformance.providers.test_scripted_submission import Saver, case, submit

from mission_control.adapters.providers.deep_agents.checkpoint_store import config_for
from mission_control.adapters.providers.deep_agents.classify import classify
from mission_control.adapters.providers.deep_agents.mapper import StreamMapper
from mission_control.domain.record.entry_kinds import key_text


async def test_resume_pending_task_write_before_successor_commit(monkeypatch):
    saver = Saver()
    native_put = saver.aput
    calls = []

    async def drop_successor(config, checkpoint, metadata, versions):
        if metadata["step"] == 1:
            raise RuntimeError("lost successor")
        return await native_put(config, checkpoint, metadata, versions)

    def model(state):
        calls.append("model")
        reply = AIMessage(
            id="reply",
            content="answer",
            tool_calls=[{"id": "submission", "name": "submit_output", "args": {}}],
        )
        return {"messages": [reply]}

    def tools(state):
        calls.append("tools")
        return {"messages": [ToolMessage(content="accepted", tool_call_id="submission")]}

    graph = StateGraph(MessagesState)
    graph.add_node("model", model)
    graph.add_node("tools", tools)
    graph.add_edge(START, "model")
    graph.add_edge("model", "tools")
    graph.add_edge("tools", END)
    graph = graph.compile(checkpointer=saver)
    config = config_for("recover-session")
    with monkeypatch.context() as patch:
        patch.setattr(saver, "aput", drop_successor)
        with pytest.raises(RuntimeError, match="lost successor"):
            await graph.ainvoke(
                {"messages": [HumanMessage(content="hello", id="mc:opening:1:1")]},
                config,
                durability="sync",
            )

    live = await graph.aget_state(config)
    history = [snapshot async for snapshot in graph.aget_state_history(config)]
    assert live.next == () and [task.name for task in live.tasks] == ["model"]
    assert [m.id for m in live.values["messages"]] == ["mc:opening:1:1", "reply"]
    assert all(
        message.id != "reply"
        for snapshot in history
        for message in snapshot.values.get("messages", [])
    )

    async def recorded(kind, keys):
        return {
            key_text(kind, key): SimpleNamespace(state="closed")
            for key in keys
            if key != ("reply",)
        }

    record = AsyncMock()
    record.entries.side_effect = recorded
    mapper = StreamMapper(record)
    context = SimpleNamespace(driver=(1, 2), record=record, release=None)
    spec = SimpleNamespace(unit=SimpleNamespace(attempt=1), session=1, placements=())
    klass, _ = await classify(graph, config, spec, context, mapper=mapper)
    assert klass == "at_point"
    fill = record.open_and_close.await_args
    assert fill.args == ("message", ("reply",))
    assert fill.kwargs["filled_in"] and fill.kwargs["time"].isoformat() == live.created_at
    async for part in graph.astream(None, config, stream_mode=["updates"], version="v2"):
        await mapper.part(part)
    assert (await graph.aget_state(config)).next == ()
    assert calls == ["model", "tools"]
    assert record.close.await_args.args == ("tool_call", ("submission",))
    assert record.close.await_args.kwargs["facts"]["status"] == "ok"


async def test_heartbeat_runs_while_checkpoint_read_is_blocked(monkeypatch):
    sample = case([submit()])
    spec = await sample.adapter.materialize(sample.cfg, sample.comp, None, sample.unit, 1)
    sample.ctx.delivery = (await sample.adapter.deliver(spec, sample.plan)).document
    original_read = spec.native.aget_state
    beats = asyncio.Queue()
    sample.ctx.beat = beats.put_nowait
    read_finished = False

    async def slow_read(*args, **kwargs):
        nonlocal read_finished
        if not read_finished:
            async with asyncio.timeout(15):
                assert await beats.get() is None
            read_finished = True
        return await original_read(*args, **kwargs)

    monkeypatch.setattr(spec.native, "aget_state", slow_read)
    result = await sample.adapter.drive(spec.ref, spec, sample.ctx)
    assert read_finished and (result.kind, result.end) == ("ended", "complete")
