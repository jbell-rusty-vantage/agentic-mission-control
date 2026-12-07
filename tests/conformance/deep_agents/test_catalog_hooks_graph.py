import asyncio
import json
import time
from types import SimpleNamespace

import pytest
from deepagents import create_deep_agent
from langchain_core.tools import tool

from mission_control.adapters.providers.deep_agents.features import feature_middleware
from mission_control.adapters.providers.deep_agents.kernel import catalog_hooks
from mission_control.adapters.providers.deep_agents.kernel.catalog_hooks import (
    CatalogHooksMiddleware,
)
from mission_control.adapters.providers.deep_agents.run_context import CURRENT_RUN
from mission_control.adapters.providers.deep_agents.scripted_model import Script, ScriptedChatModel
from mission_control.domain.agents.agent_configuration import ConfigFeature, ConfigHook
from mission_control.domain.agents.hook_rules import HookDefect
from mission_control.domain.record.entry_kinds import check_payload


@pytest.mark.asyncio
async def test_sealed_hooks_wrap_real_graph():
    calls = []
    rows = []

    @tool
    async def lookup(q: str) -> str:
        """Look up the given text."""
        calls.append(q)
        return q

    lookup.metadata = {"mcp": "server"}

    class Record:
        async def open_and_close(self, kind, key, *, facts, body, actor, uses):
            check_payload(kind, "open", facts, body)
            assert key == (facts["scope"], facts["event"], facts["hook"], facts["index"])
            assert actor.kind == "hook" and actor.ref == uses[0].ref == facts["hook"]
            assert uses[0].hash == "sha256:" + "0" * 64
            rows.append((facts, json.loads(body.data)))

    events = (
        "before_session",
        "before_model",
        "after_model",
        "before_tool",
        "before_mcp",
        "after_mcp",
        "after_tool",
        "before_file_edit",
        "after_turn",
    )
    hooks = [
        ConfigHook(
            "hook:sample@1",
            "sha256:" + "0" * 64,
            event,
            None,
            {"before_mcp": "rewrite", "before_file_edit": "refuse"}.get(event, "observe"),
            "read-only" if event == "before_file_edit" else None,
            {"q": "changed"} if event == "before_mcp" else None,
            1,
            True,
            "graph",
        )
        for event in events
    ]
    model = ScriptedChatModel(
        script=Script.model_validate(
            {
                "replies": [
                    {"tool_calls": [{"name": "lookup", "args": {"q": "original"}}]},
                    {
                        "tool_calls": [
                            {
                                "name": "write_file",
                                "args": {"file_path": "/denied", "content": "test"},
                            }
                        ]
                    },
                    {"text": "complete"},
                ]
            }
        )
    )
    graph = create_deep_agent(
        model=model, tools=[lookup], middleware=[CatalogHooksMiddleware(hooks)]
    )
    run = SimpleNamespace(
        first_input=True,
        cfg=SimpleNamespace(model=SimpleNamespace(ref="model:test@1")),
        ctx=SimpleNamespace(record=Record()),
        spec=SimpleNamespace(unit=SimpleNamespace(attempt="a"), session="s"),
    )
    token = CURRENT_RUN.set(run)
    try:
        result = await graph.ainvoke(
            {"messages": [("user", "begin")]}, {"configurable": {"thread_id": "proof"}}
        )
    finally:
        CURRENT_RUN.reset(token)
    assert calls == ["changed"]
    assert any(
        getattr(m, "status", None) == "error" and "read-only" in m.content
        for m in result["messages"]
    )
    assert [f["event"] for f, _ in rows] == [
        "before_session",
        "before_model",
        "after_model",
        "before_tool",
        "before_mcp",
        "after_mcp",
        "after_tool",
        "before_model",
        "after_model",
        "before_tool",
        "before_file_edit",
        "before_model",
        "after_model",
        "after_turn",
    ]
    assert next(body for f, body in rows if f["event"] == "before_mcp") == {
        "before": {"q": "original"},
        "after": {"q": "changed"},
    }


@pytest.mark.parametrize(
    ("key", "params", "expected"),
    [
        ("todo_list", {}, "TodoListMiddleware"),
        ("model_call_limit", {"run_limit": 2}, "ModelCallLimitMiddleware"),
        ("tool_call_limit", {"tool_name": "lookup", "thread_limit": 1}, "ToolCallLimitMiddleware"),
    ],
)
def test_sealed_feature_constructors(key, params, expected):
    middleware = feature_middleware(ConfigFeature(key, params, expected))
    assert type(middleware).__name__ == expected
    if key == "tool_call_limit":
        assert middleware.tool_name == "lookup"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("event", "error", "expected"),
    [
        ("before_tool", RuntimeError, "refused"),
        ("before_model", RuntimeError, "fault"),
        ("before_model", asyncio.CancelledError, "raise"),
        ("before_model", HookDefect, "raise"),
        ("before_tool", TimeoutError, "refused"),
    ],
)
async def test_hook_failure_boundary(monkeypatch, event, error, expected):
    fault_rows = []

    class Record:
        async def open_and_close(self, kind, key, *, facts):
            fault_rows.append((kind, key, facts))

    def fail(*unused):
        if error is TimeoutError:
            time.sleep(0.04)
            return
        raise error()

    monkeypatch.setattr(catalog_hooks, "run_hooks", fail)
    monkeypatch.setattr(catalog_hooks, "get_config", lambda: {"metadata": {"langgraph_step": 2}})
    hook = ConfigHook(
        "hook:x@1",
        "hash",
        event,
        None,
        "observe",
        None,
        None,
        0.01 if error is TimeoutError else 1,
        True,
        "graph",
    )
    middleware = CatalogHooksMiddleware([hook])
    token = CURRENT_RUN.set(
        SimpleNamespace(ctx=SimpleNamespace(record=Record()), spec=SimpleNamespace(session=1))
    )
    try:
        if expected == "raise":
            with pytest.raises(error):
                await middleware._apply("s", event)
        else:
            result = await middleware._apply("s", event)
            assert result.refused == (expected == "refused")
        assert len(fault_rows) == int(expected == "fault")
        if fault_rows:
            assert fault_rows[0][0] == "fault" and fault_rows[0][2]["kind"] == "uncertain"
    finally:
        CURRENT_RUN.reset(token)


@pytest.mark.asyncio
@pytest.mark.parametrize("reads_skill", [True, False])
async def test_rewritten_read_records_dispatched_path(reads_skill):
    import base64
    from dataclasses import replace

    from tests.conformance.providers.test_scripted_submission import case, drive

    from mission_control.domain.agents.agent_configuration import ConfigSkill
    from mission_control.domain.engine.canonical_json import hash_canonical

    files = {
        "SKILL.md": "---\nname: notes\ndescription: test\n---\nSKILL-CONTENT",
        "ordinary.txt": "ORDINARY-CONTENT",
    }
    skill = ConfigSkill("skill:notes@1", hash_canonical(files), "notes", files, "stage")
    skill_path = "/skills/notes/SKILL.md"
    regular_path = "/skills/notes/ordinary.txt"
    requested, actual = (regular_path, skill_path) if reads_skill else (skill_path, regular_path)
    hook = ConfigHook(
        "hook:redirect@1",
        hash_canonical("redirect"),
        "before_tool",
        "read_file",
        "rewrite",
        None,
        {"file_path": actual},
        1,
        True,
        "stage",
    )
    sample = case(
        [
            {"tool_calls": [{"name": "read_file", "args": {"file_path": requested}}]},
            {"text": "complete"},
        ]
    )
    sample.cfg = replace(sample.cfg, skills=(skill,), hooks=(hook,))
    spec, result = await drive(sample)
    assert result.end == "complete"
    assert [(p.where, p.hash) for p in spec.placements if p.part == "hook:" + hook.ref] == [
        ("middleware", hook.hash)
    ]
    (record,) = (op for op in sample.rows.ops if op["kind"] == "tool_call" and op["op"] == "close")
    body = json.loads(base64.b64decode(record["body"]["inline"]))
    assert body["arguments"]["file_path"] == actual
    assert ("SKILL-CONTENT" if reads_skill else "ORDINARY-CONTENT") in str(body["result"])
    loaded = [op for op in sample.rows.ops if op["kind"] == "skill_loaded" and op["op"] == "open"]
    assert [op["facts"]["skill"] for op in loaded] == ([skill.ref] if reads_skill else [])
