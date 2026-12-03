"""Defect: selecting an answered parallel task reused its old answer at the same checkpoint."""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

from langchain_core.messages import AIMessage, HumanMessage
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.pregel._task_status import read_task_statuses
from langgraph.types import Command, interrupt
from tests.conformance.providers.test_scripted_submission import case

from mission_control.adapters.postgres.wrappers import reads
from mission_control.adapters.providers.deep_agents.checkpoint_store import config_for
from mission_control.application.ports.provider_port import PointHandle


async def exercise_selected_parallel_release(adapter, spec, ctx):
    answers = []

    def node(question):
        def decide(state):
            reply = interrupt(question)
            answers.append((question, reply))
            return {"messages": [AIMessage(content=reply, id=question)]}

        return decide

    builder = StateGraph(MessagesState)
    for question in ("first", "other"):
        builder.add_node(question, node(question))
        builder.add_edge(START, question)
        builder.add_edge(question, END)
    saver = spec.native.checkpointer
    graph = builder.compile(checkpointer=saver)
    graph.mc_model, graph.mc_config = None, spec.native.mc_config
    spec = replace(spec, native=graph)
    thread = spec.ref.handle["thread_id"]
    config = config_for(thread)
    await saver.claim((1, 1), thread_id=thread)
    opening = HumanMessage(content="begin", id=f"mc:opening:{spec.unit.attempt}:{spec.session}")
    await graph.ainvoke({"messages": [opening]}, config, durability="sync")
    initial = await graph.aget_state(config)
    (first,) = [request for request in initial.interrupts if request.value == "first"]
    await graph.ainvoke(Command(resume={first.id: "original"}), config, durability="sync")
    partially_answered = await graph.aget_state(config)
    assert [q.value for q in partially_answered.interrupts] == ["other"]
    assert initial.config["configurable"] == partially_answered.config["configurable"]
    source = await saver.aget_tuple(initial.config)

    origin = PointHandle("provider_checkpoint", initial.config["configurable"], None)
    selected = await adapter.resume_at(spec, origin, fork=False)
    ctx.driver, ctx.release = (2, 1), {first.id: "replacement"}
    now = await adapter.drive(selected, spec, ctx)
    assert answers == [("first", "original"), ("first", "replacement")]
    assert (now.kind, now.wait_id) == ("waiting", "other")
    assert now.point.handle["checkpoint_id"] != origin.handle["checkpoint_id"]
    previous = await saver.aget_tuple(initial.config)
    assert previous.pending_writes == source.pending_writes
    current = await saver.aget_tuple({"configurable": now.point.handle})
    statuses = read_task_statuses(current.pending_writes)
    assert [q.value for s in statuses.values() for q in s.pending_interrupts] == ["other"]
    assert any(
        m.content == "replacement"
        for status in statuses.values()
        for channel, values in status.output
        if channel == "messages"
        for m in values
    )
    return {
        "origin": origin.handle["checkpoint_id"],
        "selected": now.point.handle["checkpoint_id"],
        "answers": answers,
        "waiting": now.wait_id,
    }


async def test_selected_answered_task_reruns_while_parallel_wait_is_preserved(monkeypatch):
    sample = case([])
    sample.store.pool = object()
    sample.rows.newest_fault = AsyncMock(return_value=None)
    spec = await sample.adapter.materialize(sample.cfg, sample.comp, None, sample.unit, 1)
    unit = spec.unit
    owner = SimpleNamespace(
        tenant_id=unit.tenant,
        run_id=unit.run_id,
        unit_address=unit.address,
        attempt=unit.attempt,
        session=spec.session,
    )
    monkeypatch.setattr(reads, "provider_checkpoint_get", AsyncMock(return_value=[owner]))
    await exercise_selected_parallel_release(sample.adapter, spec, sample.ctx)
