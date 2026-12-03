"""Defect: durable truncated replies lost their ending when a successor checkpoint failed."""

from unittest.mock import patch

import pytest
from tests.conformance.providers.test_scripted_submission import case

from mission_control.adapters.providers.deep_agents.checkpoint_store import config_for
from mission_control.adapters.providers.deep_agents.scripted_model import ScriptedChatModel


async def exercise_truncated_reply(adapter, spec, ctx, lost_step):
    saver = spec.native.checkpointer
    store = saver.aput
    calls = []
    chunks = ScriptedChatModel._chunks

    def observe(model, messages):
        calls.append(len(messages))
        yield from chunks(model, messages)

    async def lose_successor(config, checkpoint, metadata, versions):
        if metadata["step"] == lost_step:
            raise ConnectionAbortedError("lost successor")
        return await store(config, checkpoint, metadata, versions)

    with patch.object(ScriptedChatModel, "_chunks", observe):
        with patch.object(saver, "aput", lose_successor):
            with pytest.raises(ConnectionAbortedError, match="lost successor"):
                await adapter.drive(spec.ref, spec, ctx)
        config = config_for(spec.ref.handle["thread_id"])
        lost = await saver.aget_tuple(config)
        assert lost.metadata["step"] == lost_step - 1 and lost.pending_writes
        state = await spec.native.aget_state(config)
        assert (
            state.tasks
            and state.values["messages"][-1].response_metadata["normalized_finish_reason"]
            == "length"
        )
        ctx.driver = (1, 2)
        result = await adapter.drive(spec.ref, spec, ctx)
    assert len(calls) == 1
    assert result.kind == "ended" and result.end == "cut_short"
    assert result.point.handle["checkpoint_id"] != lost.checkpoint["id"]
    return result


@pytest.mark.parametrize("lost_step", [5, 6])
async def test_recovered_after_model_task_preserves_truncation(lost_step):
    sample = case([{"text": "truncated", "fault": "cut_short"}])
    spec = await sample.adapter.materialize(sample.cfg, sample.comp, None, sample.unit, 1)
    sample.ctx.delivery = (await sample.adapter.deliver(spec, sample.plan)).document
    await exercise_truncated_reply(sample.adapter, spec, sample.ctx, lost_step)
    faults = [op for op in sample.rows.ops if op.get("kind") == "fault" and op["op"] == "open"]
    assert [op["facts"]["kind"] for op in faults] == ["cut_short"]
