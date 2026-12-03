"""Defect: a resumed graph loses durable work or stops heartbeating while reading its checkpoint."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.graph import END, START, MessagesState, StateGraph
from tests.conformance.providers.test_scripted_submission import case, submit

from mission_control.adapters.providers.deep_agents.checkpoint_store import config_for
from mission_control.adapters.providers.deep_agents.classify import classify
from mission_control.adapters.providers.deep_agents.mapper import StreamMapper
from mission_control.domain.record.entry_kinds import key_text


async def test_resume_pending_task_write_before_successor_commit(monkeypatch):
    sample = case([])
    saver = sample.store.saver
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
    actual_spec = await sample.adapter.materialize(sample.cfg, sample.comp, None, sample.unit, 1)
    config = config_for(actual_spec.ref.handle["thread_id"])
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
    assert await sample.adapter.history_gap(actual_spec.ref, record) == ("message:reply",)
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


async def test_missing_point_suffix_filled_in_checkpoint_order():
    from datetime import datetime

    from mission_control.adapters.providers.deep_agents.classify import (
        checkpoint_ancestors,
        missing_points,
    )

    sample = case([submit()])
    spec = await sample.adapter.materialize(sample.cfg, sample.comp, None, sample.unit, 1)
    sample.ctx.delivery = (await sample.adapter.deliver(spec, sample.plan)).document
    result = await sample.adapter.drive(spec.ref, spec, sample.ctx)
    assert result.end == "complete"
    config = config_for(spec.ref.handle["thread_id"])
    saved = [s async for s in sample.store.saver.alist(config)]
    expected = [s.checkpoint["id"] for s in reversed(saved[:2])]
    recovered = set()

    async def recorded(kind, keys):
        return {
            key_text(kind, key): SimpleNamespace(state="closed")
            for key in keys
            if kind != "point" or key[1] not in expected or key[1] in recovered
        }

    async def write(kind, key, **kwargs):
        assert kind == "point" and key[1] in expected
        item = next(s for s in saved if s.checkpoint["id"] == key[1])
        assert kwargs["filled_in"] and kwargs["time"] == datetime.fromisoformat(
            item.checkpoint["ts"]
        )
        assert kwargs["facts"]["step"] == item.metadata["step"]
        recovered.add(key[1])

    record = AsyncMock()
    record.entries.side_effect = recorded
    record.open_and_close.side_effect = write
    sample.ctx.record, sample.ctx.driver = record, (1, 2)
    gap = tuple(key_text("point", ("", checkpoint)) for checkpoint in expected)
    assert await sample.adapter.history_gap(spec.ref, record) == gap
    assert [
        key[1]
        for key, *_ in await missing_points(
            await checkpoint_ancestors(sample.store.saver, saved[0].config), record
        )
    ] == expected
    klass, _ = await classify(spec.native, config, spec, sample.ctx)
    assert klass == "ended_unobserved"
    assert [c.args[1][1] for c in record.open_and_close.await_args_list] == expected
    assert await sample.adapter.history_gap(spec.ref, record) == ()


async def test_completed_model_usage_commits_before_package_task_writes(monkeypatch):
    sample = case([{**submit(), "usage": {"input_tokens": 120, "output_tokens": 40}}])
    spec = await sample.adapter.materialize(sample.cfg, sample.comp, None, sample.unit, 1)
    sample.ctx.delivery = (await sample.adapter.deliver(spec, sample.plan)).document
    saver = sample.store.saver
    put = saver.aput_writes
    observed = []

    async def publish(config, writes, task_id, task_path=""):
        for channel, values in writes:
            if channel == "messages" and any(isinstance(m, AIMessage) for m in values):
                (receipt,) = [
                    op
                    for op in sample.rows.ops
                    if op["kind"] == "model_call" and op["op"] == "close"
                ]
                facts = receipt["facts"]
                assert (facts["input_tokens"], facts["output_tokens"], facts["finish_reason"]) == (
                    120,
                    40,
                    "tool_calls",
                )
                assert facts["duration_ms"] >= 0
                observed.append(receipt["key"])
        await put(config, writes, task_id, task_path)

    monkeypatch.setattr(saver, "aput_writes", publish)
    result = await sample.adapter.drive(spec.ref, spec, sample.ctx)
    assert result.end == "complete" and len(observed) == 1

    absent = False

    async def legacy_rows(kind, keys):
        rows = {}
        for key in keys:
            text = key_text(kind, key)
            if absent and text in observed:
                continue
            rows[text] = SimpleNamespace(
                key=text, state="abandoned" if text in observed else "closed"
            )
        return rows

    record = AsyncMock()
    record.entries.side_effect = legacy_rows
    assert await sample.adapter.history_gap(spec.ref, record) == tuple(observed)
    absent = True
    assert await sample.adapter.history_gap(spec.ref, record) == tuple(observed)


async def test_waiting_dispatch_uses_interrupt_observed_by_classification():
    from mission_control.adapters.providers.deep_agents.drive import _input

    sample = case([submit()])
    spec = await sample.adapter.materialize(sample.cfg, sample.comp, None, sample.unit, 1)
    state = SimpleNamespace(
        next=("tools",),
        interrupts=(SimpleNamespace(value="hold-1"),),
        values={"messages": [HumanMessage(content="hello", id="mc:opening:1:1")]},
        created_at="2026-01-01T00:00:00+00:00",
        config=config_for("waiting", checkpoint="saved"),
        metadata={"step": 1},
    )
    graph = spec.native
    graph.checkpointer.aget_tuple = AsyncMock(
        return_value=SimpleNamespace(
            checkpoint={"id": "saved", "ts": state.created_at},
            metadata=state.metadata,
            config=state.config,
            parent_config=None,
            pending_writes=(),
        )
    )
    graph.aget_state = AsyncMock(side_effect=[state, AssertionError("waiting read raced")])
    record = AsyncMock()

    async def recorded(kind, keys):
        return {key_text(kind, k): SimpleNamespace(state="closed") for k in keys}

    record.entries.side_effect = recorded
    sample.ctx.record = record
    mapper = StreamMapper(record)
    klass, _ = await classify(graph, state.config, spec, sample.ctx, mapper=mapper)
    answer = await _input(
        spec.ref, SimpleNamespace(ctx=sample.ctx, spec=spec), klass, state.config, mapper
    )
    assert (answer.kind, answer.wait_id) == ("waiting", "hold-1")
