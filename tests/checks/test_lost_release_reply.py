"""Defect: retrying a lost activity result applied an old release to a new question."""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.types import Command, interrupt
from tests.conformance.providers.test_scripted_submission import case

from mission_control.adapters.postgres.wrappers import reads
from mission_control.adapters.providers.deep_agents.checkpoint_store import config_for
from mission_control.application.ports.provider_port import PointHandle


async def exercise_lost_response(adapter, spec, ctx, changed_prompt, historical=True):
    saver = spec.native.checkpointer
    config = config_for(spec.ref.handle["thread_id"])
    prompt = "approval"
    answers = []

    def ask(state):
        value = interrupt(prompt)
        answers.append(value["answer"])
        return {"messages": [AIMessage(content=value["answer"])]}

    def more(state):
        count = sum(isinstance(m, AIMessage) for m in state["messages"])
        return END if changed_prompt or count == 2 else "tools"

    builder = StateGraph(MessagesState)
    builder.add_node("tools", ask)
    builder.add_edge(START, "tools")
    builder.add_conditional_edges("tools", more)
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
    source = await graph.aget_state(config)
    (original,) = source.interrupts
    origin = PointHandle("provider_checkpoint", source.config["configurable"], None)
    selected = spec.ref
    if historical:
        while source.interrupts:
            await graph.ainvoke(
                Command(resume={source.interrupts[0].id: {"answer": "old"}}),
                config,
                durability="sync",
            )
            source = await graph.aget_state(config)
        answers.clear()
        if changed_prompt:
            prompt = "a different question"

        selected = await adapter.resume_at(spec, origin, fork=False)
    decision = {"answer": "first release"}
    ctx.driver, ctx.release = (
        (2, 1),
        decision if changed_prompt or not historical else {original.id: decision},
    )
    first = await adapter.drive(selected, spec, ctx)
    assert first.kind == "waiting" and first.wait_id == prompt
    expected = [] if changed_prompt else ["first release"]
    assert answers == expected
    # The workflow receives no result and Temporal repeats the same logical drive.
    ctx.driver = (2, 2)
    retry = await adapter.drive(selected, spec, ctx)
    assert retry == first and answers == expected
    current = await graph.aget_state({"configurable": retry.point.handle})
    (next_question,) = current.interrupts
    ctx.driver = (3, 1)
    fresh = {"answer": "new logical release"}
    ctx.release = fresh if changed_prompt else {next_question.id: fresh}
    result = await adapter.drive(selected, spec, ctx)
    assert result.kind == "ended" and result.end == "complete"
    assert answers == [*expected, "new logical release"]
    return original.id, next_question.id, answers, first.point.handle, result.point.handle


@pytest.mark.parametrize(
    ("changed_prompt", "historical"), [(False, True), (True, True), (False, False)]
)
async def test_lost_response_preserves_original_approval(monkeypatch, changed_prompt, historical):
    sample = case([])
    sample.store.pool = object()
    spec = await sample.adapter.materialize(sample.cfg, sample.comp, None, sample.unit, 1)
    owner = SimpleNamespace(
        tenant_id=spec.unit.tenant,
        run_id=spec.unit.run_id,
        unit_address=spec.unit.address,
        attempt=spec.unit.attempt,
        session=spec.session,
    )
    monkeypatch.setattr(reads, "provider_checkpoint_get", AsyncMock(return_value=[owner]))
    await exercise_lost_response(sample.adapter, spec, sample.ctx, changed_prompt, historical)
