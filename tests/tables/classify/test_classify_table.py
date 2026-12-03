"""Walk A3 with the pinned package's state messages and the session record's durable keys."""

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
import yaml
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.types import StateSnapshot

from mission_control.adapters.providers.deep_agents.classify import classify
from mission_control.adapters.providers.deep_agents.drive import drive
from mission_control.adapters.providers.deep_agents.mapper import StreamMapper
from mission_control.application.ports.provider_port import PlacedItem, TurnUncertain
from mission_control.domain.engine.canonical_json import hash_canonical
from mission_control.domain.record.entry_kinds import key_text

CASES = yaml.safe_load((Path(__file__).parent / "cases/classes.yaml").read_bytes())


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["name"])
async def test_classify(case):
    config = {
        "configurable": {"thread_id": "thread", "checkpoint_id": "checkpoint", "checkpoint_ns": ""}
    }
    opened = case.get("opening", True)
    messages = []
    if opened:
        first = "mc:opening:1:1" if opened is True else "mc:opening:1:0"
        messages.append(HumanMessage(content="hello", id=first))
    calls = [
        {"id": str(i), "name": name, "args": {}} for i, name in enumerate(case.get("pending", []))
    ]
    if calls or case.get("missing") == "message":
        messages.append(AIMessage(id="reply", content="reply", tool_calls=calls))
    if case.get("answered"):
        messages.append(ToolMessage(tool_call_id="0", content="done"))
    when = datetime(2026, 1, 1, tzinfo=UTC)
    state = StateSnapshot(
        values={"messages": messages},
        next=tuple(case["next"]),
        config=config,
        metadata=None,
        created_at=when.isoformat(),
        parent_config=None,
        tasks=(),
        interrupts=(SimpleNamespace(value="review"),) if case.get("interrupt") else (),
    )

    async def history(_):
        yield state

    async def entries(kind, keys):
        return {
            key_text(kind, key): SimpleNamespace(state="closed")
            for key in keys
            if not (kind == case.get("missing") and key in {("reply",), ("0",), ("", "checkpoint")})
        }

    graph = SimpleNamespace(
        checkpointer=AsyncMock(),
        aget_state=AsyncMock(return_value=state),
        aget_state_history=history,
    )

    async def checkpoints(_):
        yield SimpleNamespace(
            checkpoint={"id": "checkpoint", "ts": when.isoformat()},
            metadata={"step": 1},
            config=config,
            parent_config=None,
        )

    graph.checkpointer.alist = checkpoints
    record = AsyncMock()
    record.entries.side_effect = entries
    events = Mock()
    events.attach_mock(graph.checkpointer.claim, "claim")
    events.attach_mock(record.abandon_open, "abandon")
    events.attach_mock(graph.aget_state, "state")
    events.attach_mock(record.flush, "flush")
    spec = SimpleNamespace(
        ref=SimpleNamespace(handle={"thread_id": "original"}),
        unit=SimpleNamespace(attempt=1),
        session=1,
        placements=[
            PlacedItem("backend", "backend", hash_canonical(case.get("backend", "StateBackend")))
        ],
    )
    driver = tuple(case.get("driver", [1, 2]))
    mapper = StreamMapper(record)
    klass, point = await classify(
        graph,
        config,
        spec,
        SimpleNamespace(driver=driver, record=record, release=case.get("release")),
        mapper=mapper,
    )
    if driver == (1, 1):
        assert [call[0] for call in events.mock_calls] == ["claim", "state"]
    else:
        assert [call[0] for call in events.mock_calls] == ["claim", "abandon", "flush", "state"]
        record.abandon_open.assert_awaited_once_with(
            "worker_lost" if driver[1] > 1 else "interrupted"
        )
    graph.checkpointer.claim.assert_awaited_once_with(driver, thread_id="thread")
    assert klass == case["expected"]
    if klass == "not_started":
        assert point is None
    else:
        assert point.kind == "provider_checkpoint"
        assert point.handle == config["configurable"]
    if case.get("reopen"):
        record.open.assert_awaited_once_with(
            "tool_call", ("0",), facts={"call_id": "0", "tool": calls[0]["name"]}
        )
    else:
        record.open.assert_not_awaited()
    if case.get("missing"):
        fill = record.open_and_close.await_args
        assert fill.args[0] == case["missing"]
        assert fill.kwargs["filled_in"] is True
        assert fill.kwargs["time"] == when
    else:
        record.open_and_close.assert_not_awaited()
    if case.get("release"):
        await mapper.part(
            {
                "type": "updates",
                "data": {
                    "tools": {
                        "messages": [
                            ToolMessage(content="accepted", tool_call_id=calls[0]["id"]),
                        ]
                    }
                },
            }
        )
        assert record.close.await_args.args == ("tool_call", ("0",))
    if klass == "uncertain":
        record.entries.assert_not_awaited()
        spec.native = graph
        graph.mc_config = SimpleNamespace()
        context = SimpleNamespace(driver=driver, record=record, release=None, beat=Mock())
        with pytest.raises(TurnUncertain) as uncertain:
            await drive(AsyncMock(), spec.ref, spec, context)
        assert uncertain.value.point == point
        context.beat.assert_called_once_with(point)
