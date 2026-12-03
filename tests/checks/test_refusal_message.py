"""Defect: a completed refusal reply is abandoned, or a partially streamed reply is closed."""

import base64

import pytest
from tests.conformance.providers.test_scripted_submission import case, drive

from mission_control.adapters.providers.deep_agents.scripted_model import ScriptedChatModel


async def test_pinned_refusal_closes_its_streamed_reply():
    text = "I cannot supply that response."
    sample = case([{"text": text, "fault": "refusal"}])
    session, result = await drive(sample)
    key = f"message:mc:reply:{session.ref.handle['thread_id']}:1"
    events = [op for op in sample.rows.ops if op.get("key") == key]
    assert (result.kind, result.end) == ("ended", "declined")
    assert [e["op"] for e in events] == ["open", "close"]
    assert events[-1]["facts"]["chars"] == len(text)
    assert base64.b64decode(events[-1]["body"]["inline"]) == text.encode()


async def test_pinned_interrupted_reply_stays_open(monkeypatch):
    native = ScriptedChatModel._chunks

    def interrupted(model, messages):
        yield next(iter(native(model, messages)))
        raise OSError("connection interrupted")

    monkeypatch.setattr(ScriptedChatModel, "_chunks", interrupted)
    sample = case([{"text": "The rest of this reply never arrives."}])
    with pytest.raises(OSError, match="connection interrupted"):
        await drive(sample)
    events = [op for op in sample.rows.ops if str(op.get("key")).startswith("message:mc:reply:")]
    assert [e["op"] for e in events] == ["open"]
