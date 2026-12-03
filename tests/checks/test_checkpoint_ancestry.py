"""Defect: reconciling a selected checkpoint decodes an unreadable sibling checkpoint."""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.graph import END, START, MessagesState, StateGraph
from tests.conformance.providers.test_scripted_submission import case

from mission_control.adapters.postgres.scope import Scope
from mission_control.adapters.postgres.wrappers import reads
from mission_control.adapters.providers.deep_agents.checkpoint_store import (
    CheckpointStore,
    config_for,
)
from mission_control.application.ports.provider_port import PointHandle
from mission_control.domain.record.entry_kinds import key_text
from mission_control.domain.surface.edge_types import TenantId


async def test_selected_branch_fills_only_its_own_partial_history(monkeypatch):
    sample = case([{"text": "done"}])
    sample.store.pool = object()
    saver = sample.store.saver
    spec = await sample.adapter.materialize(sample.cfg, sample.comp, None, sample.unit, 1)

    class BranchState(MessagesState):
        files: dict

    graph = StateGraph(BranchState)

    def reply(state):
        message = state["messages"][-1]
        return {
            "messages": [AIMessage(content="done", id=f"reply-{message.id}")],
            "files": {"/selected.txt": {"content": message.content}},
        }

    graph.add_node("model", reply)
    graph.add_edge(START, "model")
    graph.add_edge("model", END)
    graph = graph.compile(checkpointer=saver)
    graph.mc_config = spec.native.mc_config
    spec = replace(spec, native=graph)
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
    record.newest_fault.return_value = None
    sample.ctx.driver, sample.ctx.record = (1, 2), record
    unit = sample.unit
    scope = Scope(TenantId(unit.tenant), unit.application)
    marker_saver = CheckpointStore(sample.store.pool, sample.custody).for_session(
        scope, unit.run_id, unit.address, unit.attempt, spec.session
    )
    saver.selection = marker_saver.selection
    owner = SimpleNamespace(
        tenant_id=unit.tenant,
        run_id=unit.run_id,
        unit_address=unit.address,
        attempt=unit.attempt,
        session=spec.session,
    )
    lookup = AsyncMock(return_value=[owner])
    find_selection = AsyncMock(return_value=[])
    monkeypatch.setattr(reads, "provider_checkpoint_get", lookup)
    monkeypatch.setattr(reads, "provider_checkpoint_list", find_selection)
    point = PointHandle("provider_checkpoint", selected.config["configurable"], None)
    session = await sample.adapter.resume_at(spec, point, fork=False)
    result = await sample.adapter.drive(session, spec, sample.ctx)
    assert result.kind == "ended" and result.end == "complete" and result.point == point
    assert [call.args for call in lookup.await_args_list] == [
        (sample.store.pool, scope, "branch-recovery", "", selected.checkpoint["id"]),
    ]
    marker = f"{session.handle['selection_id']}:branch-recovery::{selected.checkpoint['id']}"
    find_selection.assert_awaited_once_with(
        sample.store.pool, scope, "branch-recovery", "", None, {"mc_resume_selection": marker}, 1
    )
    expected = ("message:reply-selected", *(key_text("point", ("", p)) for p in points))
    assert await sample.adapter.history_gap(session, record) == expected
    (output,) = await sample.adapter.collect(session)
    assert output.path == "/selected.txt" and sample.custody.blobs[output.hash] == b"selected"
    fills = record.open_and_close.await_args_list
    assert [call.args for call in fills] == [
        ("message", ("reply-selected",)),
        *(("point", ("", point)) for point in points),
    ]
    assert all(call.kwargs["filled_in"] for call in fills)
    assert [call.kwargs["time"] for call in fills[1:]] == sorted(
        call.kwargs["time"] for call in fills[1:]
    )
