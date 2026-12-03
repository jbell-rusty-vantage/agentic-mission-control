"""Check the lifecycle and stable keys of each stream row in 06 §18.5."""

from pathlib import Path
from unittest.mock import AsyncMock

import pytest
import yaml
from langchain_core.messages import AIMessage, AIMessageChunk, ToolMessage
from tests.conformance.providers.test_scripted_submission import case as graph_case
from tests.conformance.providers.test_scripted_submission import drive

from mission_control.adapters.providers.deep_agents.mapper import StreamMapper, tool_kind
from mission_control.domain.record.entry_kinds import ENTRY_KINDS

CASES = Path(__file__).parent / "cases"


@pytest.mark.parametrize(
    "row", yaml.safe_load((CASES / "stream.yaml").read_bytes()), ids=lambda row: row["name"]
)
async def test_stream_row(row):
    if "tools" in row:
        assert {name: tool_kind(name) for name in row["tools"]} == row["tools"]
        return
    if "deferred" in row:
        for name, owner in row["deferred"].items():
            assert not ENTRY_KINDS[name].built and ENTRY_KINDS[name].owner == owner
        return
    sink = AsyncMock()
    mapper = StreamMapper(sink)
    for step in row["parts"]:
        kind, data = next(iter(step.items()))
        if kind == "pending":
            await mapper.pending_call(data)
            continue
        if kind == "chunk":
            part = {"type": "messages", "data": (AIMessageChunk(**data), {})}
        elif kind in ("model", "tool"):
            node, message = (
                ("model", AIMessage(**data)) if kind == "model" else ("tools", ToolMessage(**data))
            )
            part = {"type": "updates", "data": {node: {"messages": [message]}}}
        elif kind == "checkpoint":
            handle = {"checkpoint_ns": "", "thread_id": "thread", "checkpoint_id": data}
            part = {"type": "checkpoints", "data": {"config": {"configurable": handle}}}
        else:
            part = {"type": kind, "data": data}
        await mapper.part(part)
    events = [
        [name, args[0], list(args[1])] if args else [name] for name, args, _ in sink.mock_calls
    ]
    assert events == row["events"]
    if "keys" in row:
        assert sorted(
            {(kind, tuple(key)) for _, kind, key in (e for e in events if len(e) == 3)}
        ) == [(kind, tuple(key)) for kind, key in row["keys"]]
    if "body" in row:
        assert sink.close.await_args.kwargs["body"].data.decode() == row["body"]
    if "status" in row:
        assert sink.close.await_args.kwargs["facts"]["status"] == row["status"]


@pytest.mark.parametrize(
    "row", yaml.safe_load((CASES / "kernel.yaml").read_bytes()), ids=lambda row: row["name"]
)
async def test_kernel_owned_row(row):
    fixture = graph_case(row["replies"])
    await drive(fixture)
    for kind, phases in row["phases"].items():
        operations = [op for op in fixture.rows.ops if op.get("kind") == kind]
        assert [op["op"] for op in operations] == phases
        for phase, expected in ((p, row.get(p, {}).get(kind, {})) for p in ("open", "close")):
            if expected:
                actual = next(op["facts"] for op in operations if op["op"] == phase)
                assert {key: actual[key] for key in expected} == expected
