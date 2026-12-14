"""Keep the direct operator journal and the Deep Agents record on distinct lanes."""

import pytest
from tools.record.provider_observations import Trail


def test_stream_and_receipt_have_no_run_effect() -> None:
    trail = Trail()
    event = {"sequence_number": 0, "type": "response.output_text.delta", "delta": "private text"}
    delta = trail.response("3.68.0", "s", "step", event)
    assert trail.response("3.68.0", "s", "step", event) == delta
    assert "private text" not in repr(delta)
    assert delta.kind == "openai.text.delta"
    with pytest.raises(ValueError, match="Conflicting native occurrence"):
        trail.response("3.68.0", "s", "step", {**event, "delta": "other"})
    for status in ("failed", "incomplete", "completed"):
        native = {"type": "response." + status, "sequence_number": 1}
        terminal = trail.response("3.68.0", "s", status, native)
        assert terminal.kind == "openai.response." + status
        journal = {"state": "received", "call": "responses.create", "status": status}
        saved = trail.response("3.68.0", "s", status, journal)
        assert saved.kind == "openai.turn.received" and saved.state == status
        assert saved.lane == terminal.lane and saved.occurrence != terminal.occurrence
    missing = {"call": "responses.create", "state": "pending_or_unknown"}
    held = trail.response("3.68.0", "s", "step", missing)
    assert held.kind == "openai.turn.uncertain" and held.state == "unobserved"
    assert held.lane == delta.lane
    assert held != Trail().response("3.68.0", "s", "step", missing)


def test_points_and_tasks_are_not_admitted_children() -> None:
    trail = Trail()
    record = {
        "kind": "subagent_call",
        "kind_version": 1,
        "reopened": 0,
        "state": "closed",
        "address": "research/attempt:1/session:1/entry:3",
        "facts": {"tool": "private task"},
    }
    task = trail.deep("0.7.43", "r", record)
    assert task and task.kind == "deep_agents.task_call" and "private task" not in repr(task)
    assert trail.deep("0.7.43", "r", {**record, "kind": "reasoning"}) is None
    point = dict(record, kind="point", address="research/attempt:1/session:1/entry:4")
    facts = {"kind": "provider_checkpoint", "handle": {"checkpoint_ns": "private namespace"}}
    saved = trail.deep("0.7.43", "r", dict(point, facts=facts))
    assert saved and saved.kind == "deep_agents.checkpoint" and saved.namespace
    assert "private namespace" not in repr(saved)
    later = trail.deep("0.7.43", "r", dict(point, facts=facts, reopened=1))
    assert later and saved.occurrence != later.occurrence
    assert saved.lane == later.lane == task.lane
    other = trail.deep("0.7.43", "other", dict(point, kind_version=2))
    assert other and other.kind == "provider.unknown" and other.lane != saved.lane
    with pytest.raises(ValueError, match="Missing native sequence"):
        trail.response("3.68.0", "s", "step", {"type": "point"})
