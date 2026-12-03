"""Defect: a completed child or an answered parallel interrupt hid a pending parent wait."""

from dataclasses import replace

from langchain_core.messages import AIMessage
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.types import interrupt
from tests.conformance.providers.test_scripted_submission import case

from mission_control.adapters.providers.deep_agents.checkpoint_store import config_for


async def exercise_parallel_interrupts(adapter, spec, ctx):
    def completed_child(state):
        return {"messages": [AIMessage(content="child finished")]}

    def approve_first(state):
        return {"messages": [AIMessage(content=str(interrupt("first question")))]}

    def approve_second(state):
        return {"messages": [AIMessage(content=str(interrupt("second question")))]}

    child = StateGraph(MessagesState)
    child.add_node("child_work", completed_child)
    child.add_edge(START, "child_work")
    child.add_edge("child_work", END)
    parent = StateGraph(MessagesState)
    parent.add_node("child", child.compile())
    parent.add_node("first", approve_first)
    parent.add_node("second", approve_second)
    for node in ("child", "first", "second"):
        parent.add_edge(START, node)
        parent.add_edge(node, END)
    graph = parent.compile(checkpointer=spec.native.checkpointer)
    graph.mc_model = None
    graph.mc_config = spec.native.mc_config
    spec = replace(spec, native=graph)

    checkpoint_parts = []
    package_stream = graph.astream

    async def observed_stream(*args, **kwargs):
        async for part in package_stream(*args, **kwargs):
            if part["type"] == "checkpoints":
                checkpoint_parts.append(part["data"])
            yield part

    graph.astream = observed_stream
    initial = await adapter.drive(spec.ref, spec, ctx)
    config = config_for(spec.ref.handle["thread_id"])
    state = await graph.aget_state(config)
    requested = {i.value: i.id for i in state.interrupts}
    assert set(requested) == {"first question", "second question"}
    last = checkpoint_parts[-1]
    assert not last["next"] and last["config"]["configurable"]["checkpoint_ns"].startswith("child:")
    assert initial.kind == "waiting" and initial.wait_id in requested
    assert initial.point.handle == state.config["configurable"]

    ctx.driver, ctx.release = (2, 1), {requested[initial.wait_id]: "approved"}
    remaining = await adapter.drive(spec.ref, spec, ctx)
    historical = await graph.aget_state(state.config)
    live = await graph.aget_state(config)
    assert {i.value for i in historical.interrupts} == set(requested)
    assert len(live.interrupts) == 1 and live.interrupts[0].value != initial.wait_id
    assert remaining.point == initial.point
    assert (remaining.kind, remaining.wait_id) == ("waiting", live.interrupts[0].value)

    ctx.driver, ctx.release = (3, 1), {live.interrupts[0].id: "approved"}
    done = await adapter.drive(spec.ref, spec, ctx)
    assert (done.kind, done.end, done.wait_id) == ("ended", "complete", None)
    assert done.point.handle == (await graph.aget_state(config)).config["configurable"]
    return initial, remaining, done


async def test_answered_parent_wait_and_completed_child_leave_other_wait_pending():
    sample = case([])
    spec = await sample.adapter.materialize(sample.cfg, sample.comp, None, sample.unit, 1)
    sample.ctx.delivery = (await sample.adapter.deliver(spec, sample.plan)).document
    await exercise_parallel_interrupts(sample.adapter, spec, sample.ctx)
