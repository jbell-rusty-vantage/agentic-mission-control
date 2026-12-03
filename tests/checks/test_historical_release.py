"""Defect: a release at a historical interrupt could reuse the previously completed task."""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.types import Command, interrupt
from tests.conformance.providers.test_scripted_submission import case

from mission_control.adapters.postgres.wrappers import reads
from mission_control.adapters.providers.deep_agents.checkpoint_store import config_for
from mission_control.application.ports.provider_port import PointHandle


async def exercise_historical_release(adapter, spec, ctx, *, changed_question=False):
    saver = spec.native.checkpointer
    config = config_for(spec.ref.handle["thread_id"])
    builder = StateGraph(MessagesState)
    releases = []
    approval = "approval"

    def model(state):
        return {
            "messages": [
                AIMessage(
                    content="Approve",
                    id="request",
                    tool_calls=[{"name": "submit_output", "id": "approve", "args": {}}],
                )
            ]
        }

    def tools(state):
        answer = interrupt(approval)
        releases.append(answer)
        return {"messages": [ToolMessage(content=answer, tool_call_id="approve", id="answer")]}

    builder.add_node("model", model)
    builder.add_node("tools", tools)
    builder.add_edge(START, "model")
    builder.add_edge("model", "tools")
    builder.add_edge("tools", END)
    graph = builder.compile(checkpointer=saver)
    graph.mc_config, graph.mc_model = spec.native.mc_config, None
    spec = replace(spec, native=graph)
    await saver.claim((1, 1), thread_id=spec.ref.handle["thread_id"])
    await graph.ainvoke(
        {
            "messages": [
                HumanMessage(content="start", id=f"mc:opening:{spec.unit.attempt}:{spec.session}")
            ]
        },
        config,
        durability="sync",
    )
    wait = await graph.aget_state(config)
    (question,) = wait.interrupts
    point = PointHandle("provider_checkpoint", wait.config["configurable"], None)
    await graph.ainvoke(Command(resume={question.id: "first answer"}), config, durability="sync")
    previous = await graph.aget_state(config)
    assert previous.values["messages"][-1].content == "first answer"

    if changed_question:
        approval = "a different question"
    selected = await adapter.resume_at(spec, point, fork=False)
    ctx.driver, ctx.release = (2, 1), {question.id: "second answer"}
    end = await adapter.drive(selected, spec, ctx)
    if changed_question:
        assert (end.kind, end.wait_id) == ("waiting", approval)
        assert releases == ["first answer"]
        return None
    assert end.kind == "ended" and end.end == "complete"
    current = await graph.aget_state({"configurable": end.point.handle})
    assert releases == ["first answer", "second answer"]
    assert current.values["messages"][-1].content == "second answer"
    assert end.point.handle not in (point.handle, previous.config["configurable"])
    assert (await graph.aget_state(previous.config)).values["messages"][
        -1
    ].content == "first answer"
    return [point.handle, previous.config["configurable"], end.point.handle], releases


@pytest.mark.parametrize("changed_question", [False, True])
async def test_new_release_reexecutes_the_previously_completed_task(monkeypatch, changed_question):
    sample = case([])
    sample.store.pool = object()
    spec = await sample.adapter.materialize(sample.cfg, sample.comp, None, sample.unit, 1)
    owner = SimpleNamespace(
        tenant_id=spec.unit.tenant,
        run_id=spec.unit.run_id,
        unit_address=spec.unit.address,
        attempt=spec.unit.attempt,
        session=1,
    )
    monkeypatch.setattr(reads, "provider_checkpoint_get", AsyncMock(return_value=[owner]))
    await exercise_historical_release(
        sample.adapter, spec, sample.ctx, changed_question=changed_question
    )
