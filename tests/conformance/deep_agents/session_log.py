"""Inspect a pinned scripted stream and compare it to durable entries and batches."""

from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from dataclasses import replace
from time import monotonic_ns
from unittest.mock import patch

from langgraph.config import get_config

from mission_control.adapters.providers.deep_agents.checkpoint_store import config_for
from mission_control.adapters.providers.deep_agents.classify import saved_messages
from mission_control.adapters.providers.deep_agents.mapper import StreamMapper
from mission_control.adapters.providers.deep_agents.scripted_model import ScriptedChatModel
from mission_control.application.ports.provider_port import Composition
from mission_control.domain.engine.canonical_json import hash_bytes
from mission_control.domain.engine.sealed_plan import SealedPlan
from mission_control.domain.launch.launch_types import StageStandIn, StandInItem


class RecordedSession:
    """Preserve package parts, middleware receipts and observed tool timings in arrival order."""

    def __init__(self):
        self.events = []
        self.tool_clock = []

    @contextmanager
    def observe(self, sink):
        mapping = ContextVar("recording_mapper_part", default=False)
        native_part = StreamMapper.part

        async def observe_part(mapper, part):
            self.events.append(("part", (part,), {}))
            token = mapping.set(True)
            try:
                return await native_part(mapper, part)
            finally:
                mapping.reset(token)

        def observe_receipt(name):
            native_write = getattr(sink, name)

            async def write(*args, **kwargs):
                if not mapping.get():
                    self.events.append((name, args, kwargs))
                return await native_write(*args, **kwargs)

            return write

        def clock():
            now = monotonic_ns()
            self.tool_clock.append(now)
            return now

        with ExitStack() as patches:
            patches.enter_context(patch.object(StreamMapper, "part", observe_part))
            patches.enter_context(
                patch("mission_control.adapters.providers.deep_agents.mapper.monotonic_ns", clock)
            )
            for name in ("open", "close", "open_and_close"):
                patches.enter_context(patch.object(sink, name, observe_receipt(name)))
            yield

    async def replay(self, sink):
        mapper = StreamMapper(sink)
        clock = iter(self.tool_clock)
        with patch(
            "mission_control.adapters.providers.deep_agents.mapper.monotonic_ns",
            side_effect=lambda: next(clock),
        ):
            for name, args, kwargs in self.events:
                target = mapper if name == "part" else sink
                await getattr(target, name)(*args, **kwargs)
        await sink.flush()
        assert next(clock, None) is None


async def verify_session_log_and_usage(fixture, session):
    unit = fixture.unit
    texts = [
        "First read the documentation, then write the file.",
        "A deliberately truncated last line",
    ]
    usages = [(83, 13, 5, 2), (137, 21, 17, 3)]
    replies = [
        {
            "text": texts[0],
            "fault": "rate_limit",
            "tool_calls": [
                {"name": "write_file", "args": {"file_path": "/note", "content": "written"}}
            ],
        },
        {"text": texts[1], "fault": "cut_short"},
    ]
    for reply, (incoming, outgoing, _, _) in zip(replies, usages, strict=True):
        reply["usage"] = {"input_tokens": incoming, "output_tokens": outgoing}
    model = {"kind": "scripted", "scripts": {"default": {"replies": replies}}}
    cfg = StageStandIn(
        "provider:deep_agents", StandInItem("model:default@1", model), "Test the log.", ()
    )
    plan = SealedPlan(unit.address, unit.attempt, (), hash_bytes(b"session_log"))
    spec = await fixture.adapter.materialize(
        cfg, Composition(cfg.instruction, (), None, 20000, plan.hash), None, unit, session
    )
    graph = spec.native
    ctx = fixture.context(cfg, session)
    ctx.delivery = (await fixture.adapter.deliver(spec, plan)).document
    original_chunks = ScriptedChatModel._chunks
    original_stream = graph.astream
    append = fixture.recorder.port.append_entries
    steps, chunks, duplicates, batches = {}, {}, [], []
    recording = RecordedSession()

    def with_cache_usage(scripted, messages):
        number, _ = scripted.reply(messages)
        step = get_config()["metadata"]["langgraph_step"]
        for chunk in original_chunks(scripted, messages):
            if chunk.text:
                chunks.setdefault(number, []).append(chunk.text)
            if chunk.usage_metadata is not None:
                steps[number] = step
                _, _, read, written = usages[number - 1]
                # The sealed script declares its input and output totals. The package's
                # optional provider cache detail arrives on the model's final chunk.
                chunk = chunk.model_copy(
                    update={
                        "usage_metadata": {
                            **chunk.usage_metadata,
                            "input_token_details": {"cache_read": read, "cache_creation": written},
                        }
                    }
                )
            yield chunk

    async def duplicate_one_part(*args, **kwargs):
        async for part in original_stream(*args, **kwargs):
            yield part
            if not duplicates and part["type"] == "checkpoints":
                handle = part["data"]["config"]["configurable"]
                duplicates.append(handle["checkpoint_id"])
                yield part

    async def observe_append(*args, **kwargs):
        result = await append(*args, **kwargs)
        batches.append((args[-2], len(args[-1])))
        return result

    with (
        patch.object(ScriptedChatModel, "_chunks", with_cache_usage),
        patch.object(graph, "astream", duplicate_one_part),
        patch.object(fixture.recorder.port, "append_entries", observe_append),
        recording.observe(ctx.record),
    ):
        finished = await fixture.adapter.drive(spec.ref, spec, ctx)
    assert (finished.kind, finished.end) == ("ended", "cut_short")
    rows = await fixture.entries(session)
    assert [r.seq for r in rows] == list(range(1, len(rows) + 1))
    assert len({r.key for r in rows}) == len(rows)
    assert all(r.state == "closed" for r in rows)
    assert (
        duplicates
        and sum(
            r.kind == "point" and r.facts["handle"]["checkpoint_id"] == duplicates[0] for r in rows
        )
        == 1
    )
    assert len({identity for identity, _ in batches}) == len(batches) >= 2
    assert max(size for _, size in batches) >= 2
    assert set(steps) == {1, 2} and steps[2] > steps[1]
    calls = [r for r in rows if r.kind == "model_call"]
    assert len(calls) == len(usages)
    for n, (row, usage) in enumerate(zip(calls, usages, strict=True), 1):
        assert row.key == f"model_call:{session}//{steps[n]}/0"
        assert row.facts["step"] == steps[n]
        assert (
            tuple(
                row.facts[k]
                for k in (
                    "input_tokens",
                    "output_tokens",
                    "cache_read_tokens",
                    "cache_write_tokens",
                )
            )
            == usage
        )
        assert len(chunks[n]) > 1 and "".join(chunks[n]) == texts[n - 1]
        text_row = next(
            r
            for r in rows
            if r.kind == "message"
            and r.facts["message_id"] == f"mc:reply:{spec.ref.handle['thread_id']}:{n}"
        )
        assert text_row.facts["chars"] == len(texts[n - 1])
        assert text_row.inline == texts[n - 1].encode()
    (status,) = [r for r in rows if r.kind == "provider_status"]
    (tool,) = [r for r in rows if r.kind == "tool_call"]
    (turn,) = [r for r in rows if r.kind == "turn_ended"]
    (fault,) = [r for r in rows if r.kind == "fault"]
    assert status.facts["status"] == "rate_limited" and status.facts["cleared"] is True
    assert status.facts["duration_ms"] > 0
    assert tool.facts["tool"] == "write_file" and tool.facts["status"] == "ok"
    assert fault.facts["kind"] == "cut_short" and fault.actor.kind == "provider"
    assert calls[0].seq < status.seq < tool.seq < calls[1].seq < turn.seq < fault.seq

    replay_session = session + 1
    assert await fixture.entries(replay_session) == ()
    await recording.replay(fixture.context(cfg, replay_session).record)
    recorded_again = await fixture.entries(replay_session)
    assert len(recorded_again) == len(rows)
    for actual, expected in zip(recorded_again, rows, strict=True):
        # A separate recording owns its address, run-wide position and insertion times.
        # All payloads, tool timings, keys, actors and per-session sequence numbers must match.
        assert (
            replace(
                actual,
                address=expected.address,
                position=expected.position,
                time=expected.time,
                recorded_at=expected.recorded_at,
            )
            == expected
        )
    config = config_for(spec.ref.handle["thread_id"])
    latest = await graph.checkpointer.aget_tuple(config)
    assert latest is not None
    delta = await graph.checkpointer.aget_delta_channel_history(
        config=latest.config, channels=["messages"]
    )
    assert delta["messages"]["writes"] or delta["messages"].get("seed") is not None
    rebuilt = await saved_messages(graph.checkpointer, config)
    assert rebuilt == (await graph.aget_state(config)).values["messages"]
    assert [str(message.text) for message in rebuilt if message.type == "ai"] == texts
    ctx.driver = (2, 1)
    replayed = await fixture.adapter.drive(spec.ref, spec, ctx)
    assert (replayed.kind, replayed.end) == (finished.kind, finished.end)
    assert await fixture.entries(session) == rows
    assert await fixture.adapter.history_gap(spec.ref, ctx.record) == ()
    return rows, {"model": model, "provider_usage": usages}
