"""Defect: a read-only retry lost its legacy selection when a fresh adapter read or drove it."""

from dataclasses import replace
from unittest.mock import AsyncMock

import pytest
from deepagents.middleware.filesystem import FilesystemState
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from tests.conformance.providers.test_scripted_submission import case

from mission_control.adapters.providers.deep_agents.adapter import DeepAgentsAdapter
from mission_control.adapters.providers.deep_agents.checkpoint_store import (
    CheckpointStore,
    config_for,
)
from mission_control.domain.engine.canonical_json import hash_bytes
from mission_control.domain.record.entry_kinds import key_text


async def exercise_legacy_selection(adapter, spec, ctx, empty_record, *, ended):
    def model(state):
        return {
            "messages": [
                AIMessage(
                    content="",
                    id="reply",
                    tool_calls=[{"name": "submit_output", "id": "call", "args": {}}],
                )
            ],
            "files": {"/result": {"content": "on the legacy branch", "encoding": "utf-8"}},
        }

    def tools(state):
        answer = interrupt("awaiting approval")
        return {"messages": [ToolMessage(content=answer, tool_call_id="call")]}

    builder = StateGraph(FilesystemState)
    builder.add_node("model", model)
    builder.add_node("tools", tools)
    builder.add_edge(START, "model")
    builder.add_edge("model", "tools")
    builder.add_edge("tools", END)

    def bind(saver):
        graph = builder.compile(checkpointer=saver)
        graph.mc_config, graph.mc_model = spec.native.mc_config, None
        return graph

    saver = spec.native.checkpointer
    graph = bind(saver)
    thread = spec.ref.handle["thread_id"]
    config = config_for(thread)
    await saver.claim((1, 1), thread_id=thread)
    opening = HumanMessage(content="original", id=f"mc:opening:{spec.unit.attempt}:{spec.session}")
    origin = await graph.aupdate_state(config, {"messages": [opening]}, as_node=START)
    point = origin["configurable"]["checkpoint_id"]
    legacy_marker = f"8:{thread}::{point}"
    await saver.claim((8, 1), thread_id=thread)
    await graph.ainvoke(
        None, {**origin, "metadata": {"mc_resume_selection": legacy_marker}}, durability="sync"
    )
    if ended:
        await graph.ainvoke(
            Command(resume="approved"),
            {**config, "metadata": {"mc_resume_selection": legacy_marker}},
            durability="sync",
        )
    old = await graph.aget_state(config)
    assert bool(old.interrupts) != ended and old.config["configurable"]["checkpoint_id"] != point
    legacy = replace(spec.ref, handle=dict(origin["configurable"]))
    before = [
        s.config["configurable"]["checkpoint_id"] async for s in graph.aget_state_history(config)
    ]

    ctx.driver = (8, 2)
    retried = await adapter.drive(legacy, replace(spec, native=graph), ctx)
    assert retried.point.handle == old.config["configurable"]
    assert retried.kind == ("ended" if ended else "waiting")
    assert before == [
        s.config["configurable"]["checkpoint_id"] async for s in graph.aget_state_history(config)
    ]

    # PostgreSQL must resolve this through a fresh adapter, store, saver and graph.
    store = adapter.store
    if isinstance(store, CheckpointStore):
        store = CheckpointStore(store.pool, adapter.custody)
    fresh = DeepAgentsAdapter(adapter.custody, store, adapter.production)
    fresh_graph = bind(fresh._saver(legacy))
    (output,) = await fresh.collect(legacy)
    assert (output.path, output.hash) == ("/result", hash_bytes(b"on the legacy branch"))
    head = retried.point.handle["checkpoint_id"]
    assert key_text("point", ("", head)) in await fresh.history_gap(legacy, empty_record)
    ctx.driver = (9, 1)
    assert await fresh.drive(legacy, replace(spec, native=fresh_graph), ctx) == retried
    return {
        "origin": point,
        "adopted": head,
        "kind": retried.kind,
        "graph_checkpoints": len(before),
    }


@pytest.mark.parametrize("ended", [False, True], ids=["waiting", "terminal"])
async def test_legacy_branch_survives_a_read_only_activity_retry(ended):
    sample = case([])
    sample.rows.newest_fault = AsyncMock(return_value=None)
    spec = await sample.adapter.materialize(sample.cfg, sample.comp, None, sample.unit, 1)
    await exercise_legacy_selection(
        sample.adapter, spec, sample.ctx, sample.ctx.record, ended=ended
    )
