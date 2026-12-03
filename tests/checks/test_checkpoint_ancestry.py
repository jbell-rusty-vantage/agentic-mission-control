"""Defect: reconciling a selected checkpoint decodes an unreadable sibling checkpoint."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.graph import END, START, MessagesState, StateGraph
from tests.conformance.providers.test_scripted_submission import Saver

from mission_control.adapters.providers.deep_agents.checkpoint_store import config_for
from mission_control.adapters.providers.deep_agents.classify import classify
from mission_control.domain.record.entry_kinds import key_text


async def test_selected_branch_fills_only_its_own_partial_history():
    saver = Saver()
    graph = StateGraph(MessagesState)

    def reply(state):
        message = state["messages"][-1]
        return {"messages": [AIMessage(content="done", id=f"reply-{message.id}")]}

    graph.add_node("model", reply)
    graph.add_edge(START, "model")
    graph.add_edge("model", END)
    graph = graph.compile(checkpointer=saver)
    config = config_for("branch-recovery")

    async def append(parent, identifier):
        await graph.ainvoke(
            {"messages": [HumanMessage(content=identifier, id=identifier)]},
            parent,
            durability="sync",
        )
        return await saver.aget_tuple(config)

    root = await append(config, "mc:opening:1:1")
    selected = await append(root.config, "selected")
    sibling = await append(root.config, "sibling")
    # Reading this real serialized checkpoint fails, including a thread-wide scan.
    stored = saver.storage["branch-recovery"][""]
    sibling_id = sibling.checkpoint["id"]
    _, metadata, parent = stored[sibling_id]
    stored[sibling_id] = (("unreadable-sibling", b""), metadata, parent)
    with pytest.raises(NotImplementedError, match="unreadable-sibling"):
        await saver.aget_tuple(sibling.config)

    points = [
        selected.parent_config["configurable"]["checkpoint_id"],
        selected.checkpoint["id"],
    ]
    missing = {("point", ("", point)) for point in points}
    missing.add(("message", ("reply-selected",)))

    async def recorded(kind, keys):
        return {
            key_text(kind, key): SimpleNamespace(state="closed")
            for key in keys
            if (kind, key) not in missing
        }

    record = AsyncMock()
    record.entries.side_effect = recorded
    ctx = SimpleNamespace(driver=(1, 2), record=record, release=None)
    spec = SimpleNamespace(unit=SimpleNamespace(attempt=1), session=1, placements=())
    kind, selected_point = await classify(graph, selected.config, spec, ctx)
    assert kind == "ended_unobserved"
    assert selected_point.handle == selected.config["configurable"]
    fills = record.open_and_close.await_args_list
    assert [call.args for call in fills] == [
        ("message", ("reply-selected",)),
        *(("point", ("", point)) for point in points),
    ]
    assert all(call.kwargs["filled_in"] for call in fills)
    assert [call.kwargs["time"] for call in fills[1:]] == sorted(
        call.kwargs["time"] for call in fills[1:]
    )
