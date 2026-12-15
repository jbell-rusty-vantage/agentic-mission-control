"""Exercise named child discovery and recording against the pinned SDK without a vendor."""

import base64
import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage, ToolMessage
from tests.conformance.agent_configuration import catalog_item
from tests.conformance.providers.test_scripted_submission import case, drive, submit
from tests.conformance.providers.test_subagent_models import TASK, Broker

from mission_control.adapters.providers.deep_agents.child_exchange import drive_exchange
from mission_control.adapters.providers.deep_agents.classify import _fill, gaps
from mission_control.adapters.providers.deep_agents.scripted_model import ScriptedChatModel
from mission_control.application.ports.provider_port import ProviderRefused
from mission_control.domain.agents.agent_configuration import (
    ChildProfile,
    ConfigSkill,
    child_configuration,
)
from mission_control.domain.catalog.catalog_items import read_item_file
from mission_control.domain.engine.canonical_json import hash_canonical
from mission_control.domain.record.entry_kinds import key_text

FIXTURES = Path(__file__).parent / "fixtures"
SEED = Path(__file__).resolve().parents[3] / "deployments/component-seed"
SKILL_PATH = "/skills/knowledge-research/SKILL.md"


def _sample():
    settings = read_item_file((FIXTURES / "terra-reader@1.yaml").read_bytes()).body["settings"]
    skill_ref, server_ref = settings["capabilities"]
    assert server_ref == "mcp_server:firecrawl@2"
    assert settings["model"] == "model:gpt-6-1-terra@1"
    folder = SEED / "skills/knowledge-services/knowledge-research"
    files = {"SKILL.md": (folder / "SKILL.md").read_text(encoding="utf-8")}
    reader = ConfigSkill(skill_ref, hash_canonical(files), "knowledge-research", files, "stage")
    private = {"SKILL.md": "---\nname: lead-only\ndescription: Secret method\n---\nPrivate body."}
    lead = ConfigSkill("skill:lead-only@1", hash_canonical(private), "lead-only", private, "stage")
    read = {"name": "read_file", "args": {"file_path": SKILL_PATH}}
    replies = [{"tool_calls": [read]}, {"text": "Reader report."}]
    model = catalog_item(
        "model:reader@1",
        {"kind": "scripted", "model_name": "reader", "scripts": {"reader": {"replies": replies}}},
    )
    # Only the skill is under test. No live server or model is resolved.
    profile = ChildProfile(
        "reader", "Reads.", "shared", "agent_profile:reader@1", "pin", (), (skill_ref,), model
    )
    sample = case([TASK, submit()])
    sample.cfg = replace(sample.cfg, roster=(profile,), skills=(reader, lead))
    sample.ctx.broker = Broker(sample)
    return sample, profile


@pytest.mark.asyncio
async def test_native_and_exchange_disclose_only_granted_skills(monkeypatch):
    sample, profile = _sample()
    requests = []
    original = ScriptedChatModel._chunks

    def capture(self, messages):
        requests.append((self.model_name, [message.text for message in messages]))
        yield from original(self, messages)

    monkeypatch.setattr(ScriptedChatModel, "_chunks", capture)
    monkeypatch.setattr(
        "mission_control.adapters.providers.deep_agents.child_graph.child_note",
        lambda cfg, name: f"/workspace/readers/{name}/",
    )
    operations = []
    append = sample.rows.append_entries

    async def scoped(scope, run, address, attempt, session, sub, batch, ops):
        operations.extend((sub, op) for op in ops)
        return await append(scope, run, address, attempt, session, sub, batch, ops)

    sample.rows.append_entries = scoped
    _, result = await drive(sample)
    assert result.end == "complete"
    child = child_configuration(sample.cfg, profile)
    exchange = (
        sample.adapter,
        sample.unit,
        1,
        profile,
        child,
        sample.ctx.broker.scope("second", child),
        "second",
        1,
        "exchange-thread",
        "Read now.",
        1,
    )
    assert await drive_exchange(*exchange) == ("report", "Reader report.")
    assert await drive_exchange(*exchange) == ("report", "Reader report.")
    parent = next(messages for name, messages in requests if name == "scripted")
    assert "Secret method" in parent[0] and SKILL_PATH in parent[0]
    children = [messages for name, messages in requests if name == "reader"]
    assert len(children) == 4
    for index, name in enumerate(("reader", "second")):
        initial, after = children[2 * index : 2 * index + 2]
        assert SKILL_PATH in initial[0] and "Research method and verification" in initial[0]
        assert f"/workspace/readers/{name}/" in initial[-1]
        assert "# Knowledge research" not in str(initial)
        assert "# Knowledge research" in str(after)
        assert "Secret method" not in str(after) and "lead-only" not in str(after)
        rows = [op for sub, op in operations if sub == f"sub:{name}"]
        loads = [op for op in rows if op["kind"] == "skill_loaded" and op["op"] == "open"]
        assert [op["facts"]["skill"] for op in loads] == list(profile.capabilities)
        messages = [
            base64.b64decode(op["body"]["inline"]).decode()
            for op in rows
            if op["kind"] == "message" and op["op"] == "close"
        ]
        assert messages[0] == initial[-1] and messages[-1] == "Reader report."
    # All three scripts reused call_1_0. The parent's receipt must still be for task.
    parent_calls = [
        op
        for sub, op in operations
        if sub is None and op["kind"] == "subagent_call" and op["op"] == "close"
    ]
    assert len(parent_calls) == 1
    assert (
        json.loads(base64.b64decode(parent_calls[0]["body"]["inline"]))["result"]
        == "Reader report."
    )


@pytest.mark.asyncio
async def test_async_question_answer_and_report_share_one_redacted_record(monkeypatch):
    """The later exchange reopens the same conversation without duplicating the question."""
    sample, profile = _sample()
    secret = "fixture-exact-value"

    async def keys(cfg, unit):
        return {"fixture": secret}

    monkeypatch.setattr(sample.adapter, "resolve_keys", keys)
    ask = {"name": "subagent_ask_back", "args": {"question": "Which release?"}}
    replies = [{"tool_calls": [ask]}, {"text": "Read release B."}]
    model = catalog_item(
        "model:reader@1",
        {"kind": "scripted", "model_name": "reader", "scripts": {"reader": {"replies": replies}}},
    )
    profile = replace(profile, model=model)
    child = child_configuration(sample.cfg, profile)
    ctx = sample.ctx.broker.scope("reader", child)
    args = (sample.adapter, sample.unit, 1, profile, child, ctx, "reader")
    assert await drive_exchange(*args, 1, "thread", "Read " + secret, 1) == (
        "ask_back",
        "Which release?",
    )
    assert await drive_exchange(*args, 2, "thread", "Release B.", 1) == (
        "report",
        "Read release B.",
    )
    transcript = [
        base64.b64decode(op["body"]["inline"]).decode()
        for op in sample.rows.ops
        if op["op"] == "close" and op["kind"] in {"message", "tool_call"}
    ]
    assert transcript[0] == "Read [redacted]"
    assert json.loads(transcript[2])["result"] == "Which release?"
    assert transcript[-2:] == ["Release B.", "Read release B."]


@pytest.mark.asyncio
async def test_unavailable_child_task_does_not_claim_a_delegation():
    """A child replaying the caller's script cannot dispatch a grandchild."""
    sample, profile = _sample()
    sample.cfg = replace(sample.cfg, roster=(replace(profile, model=None),))
    await drive(sample)
    calls = [
        op for op in sample.rows.ops if op["op"] == "open" and op["facts"].get("tool") == "task"
    ]
    assert [op["kind"] for op in calls] == ["subagent_call", "tool_call"]


@pytest.mark.asyncio
async def test_unknown_child_skill_is_refused_before_model_call():
    sample, profile = _sample()
    unknown = replace(profile, capabilities=("skill:not-granted@1",))
    sample.cfg = replace(sample.cfg, roster=(unknown,))
    with pytest.raises(ProviderRefused):
        await drive(sample)
    assert not sample.rows.ops


@pytest.mark.asyncio
async def test_reconciliation_preserves_specialized_kinds_and_recovers_a_real_gap():
    messages = [
        AIMessage(
            id="reply",
            content="",
            tool_calls=[
                {"name": "task", "args": {"description": "Read"}, "id": "child"},
                {"name": "execute", "args": {"command": "pwd", "timeout": 2}, "id": "cmd"},
            ],
        ),
        ToolMessage(content="Done", tool_call_id="child"),
        ToolMessage(content="/workspace", tool_call_id="cmd", artifact={"exit_code": 0}),
    ]
    existing = {"message:reply", "subagent_call:child", "shell:cmd"}

    async def entries(kind, keys):
        return {
            entry: SimpleNamespace(state="closed")
            for key in keys
            if (entry := key_text(kind, key)) in existing
        }

    sample = case([])
    record = sample.ctx.record
    record.entries = entries
    assert await gaps(messages, record) == []
    existing.remove("shell:cmd")
    existing.remove("subagent_call:child")
    missing = await gaps(messages, record)
    assert [kind for kind, *_ in missing] == ["subagent_call", "shell"]
    await _fill(
        None, [], record, missing, SimpleNamespace(created_at="2026-12-14T00:00:00Z"), "box"
    )
    await record.flush()
    opened = [op for op in sample.rows.ops if op["op"] == "open"]
    assert all(op["filled_in"] for op in opened)
    assert opened[-1]["facts"] == {"sandbox": "box", "timeout_seconds": 2, "call_id": "cmd"}
    assert json.loads(base64.b64decode(sample.rows.ops[-1]["body"]["inline"])) == {
        "command": "pwd",
        "output": "/workspace",
    }
