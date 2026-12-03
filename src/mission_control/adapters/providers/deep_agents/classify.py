"""Recover completed operations from the durable graph messages, by session key."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Iterator, Sequence
from datetime import datetime
from typing import TYPE_CHECKING, Any, cast

from deepagents.backends.protocol import FileData
from deepagents.middleware.filesystem import _file_data_delta_reducer
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolCall, ToolMessage
from langchain_core.runnables import RunnableConfig
from langgraph.channels.delta import DeltaChannel
from langgraph.checkpoint.base import BaseCheckpointSaver, CheckpointTuple
from langgraph.graph.message import _messages_delta_reducer
from langgraph.types import StateSnapshot

from mission_control.application.ports.provider_port import DriveContext, PointHandle, SessionSpec
from mission_control.domain.engine.canonical_json import hash_canonical, write_canonical
from mission_control.domain.engine.session_wire import ResumeClass
from mission_control.domain.json_value import JsonValue
from mission_control.domain.record.entry_kinds import key_text
from mission_control.domain.record.entry_types import Content, EntryActor, EntryKey, EntryRow

if TYPE_CHECKING:
    from mission_control.application.ports.provider_port import RecordSink

from .mapper import StreamMapper

type RecoveredEntry = tuple[str, EntryKey, dict[str, JsonValue], Content]


async def saved_messages(
    saver: BaseCheckpointSaver[int], config: RunnableConfig
) -> list[BaseMessage]:
    return await _saved_channel(saver, config, "messages", list, _messages_delta_reducer)


async def saved_files(
    saver: BaseCheckpointSaver[int], config: RunnableConfig
) -> dict[str, FileData]:
    return await _saved_channel(saver, config, "files", dict, _file_data_delta_reducer)


async def _saved_channel[T](
    saver: BaseCheckpointSaver[int],
    config: RunnableConfig,
    name: str,
    kind: type[T],
    reducer: Callable[[T, Any], T],
) -> T:
    saved = await saver.aget_tuple(config)
    if saved is None:
        return kind()
    history = await saver.aget_delta_channel_history(config=saved.config, channels=[name])
    info = history.get(name)
    if info is None:
        return kind()
    channel = DeltaChannel(reducer, kind).from_checkpoint(info.get("seed"))
    channel.replay_writes(info.get("writes", []))
    return cast(T, channel.get())


def facts_from_history(messages: Sequence[BaseMessage]) -> Iterator[RecoveredEntry]:
    calls: dict[str, ToolCall] = {}
    for message in messages:
        if isinstance(message, ToolMessage):
            call = calls.get(message.tool_call_id)
            if call:
                yield (
                    "tool_call",
                    (message.tool_call_id,),
                    {
                        "call_id": message.tool_call_id,
                        "tool": call["name"],
                        "status": "error" if message.status == "error" else "ok",
                    },
                    Content(
                        write_canonical({"arguments": call["args"], "result": message.content}),
                        "application/json",
                    ),
                )
        elif message.id and isinstance(message, (HumanMessage, AIMessage)):
            text = str(message.text)
            role = (
                "agent"
                if isinstance(message, AIMessage)
                else "system"
                if message.id.startswith(("mc:opening:", "mc:repair:"))
                else "person"
            )
            yield (
                "message",
                (message.id,),
                {"message_id": message.id, "role": role, "chars": len(text)},
                Content(text.encode(), "text/plain"),
            )
            for call in getattr(message, "tool_calls", ()):
                calls[call["id"]] = call


async def gaps(messages: Sequence[BaseMessage], record: RecordSink) -> list[RecoveredEntry]:
    entries = list(facts_from_history(messages))
    has: dict[str, EntryRow] = {}
    for kind in ("message", "tool_call"):
        keys = [entry[1] for entry in entries if entry[0] == kind]
        if keys:
            has.update(await record.entries(kind, keys))
    return [
        entry
        for entry in entries
        if (row := has.get(key_text(entry[0], entry[1]))) is None or row.state != "closed"
    ]


async def checkpoint_ancestors(
    saver: BaseCheckpointSaver[int], head: RunnableConfig
) -> list[CheckpointTuple]:
    # Several checkpoints can commit before their stream parts reach the record. Follow the
    # selected point's ancestry, so an in-place resume never fills a later sibling branch.
    handle = head["configurable"]
    config: RunnableConfig = {
        "configurable": {k: handle[k] for k in ("thread_id", "checkpoint_ns")}
    }
    saved = {item.checkpoint["id"]: item async for item in saver.alist(config)}
    lineage = []
    cursor = handle["checkpoint_id"]
    while cursor in saved:
        item = saved[cursor]
        lineage.append(item)
        if item.parent_config is None:
            break
        cursor = item.parent_config["configurable"]["checkpoint_id"]
    return list(reversed(lineage))


async def missing_points(
    ancestors: Sequence[CheckpointTuple], record: RecordSink
) -> list[tuple[EntryKey, PointHandle, datetime, int]]:
    keys = [
        (item.config["configurable"]["checkpoint_ns"], item.checkpoint["id"]) for item in ancestors
    ]
    existing = await record.entries("point", keys) if keys else {}
    missing: list[tuple[EntryKey, PointHandle, datetime, int]] = []
    for key, item in zip(keys, ancestors, strict=True):
        row = existing.get(key_text("point", key))
        if row is None or row.state != "closed":
            point = PointHandle("provider_checkpoint", dict(item.config["configurable"]), None)
            missing.append(
                (
                    key,
                    point,
                    datetime.fromisoformat(item.checkpoint["ts"]),
                    item.metadata.get("step", -1),
                )
            )
    return missing


async def unclosed_model_receipts(
    ancestors: Sequence[CheckpointTuple], session: int, record: RecordSink
) -> list[str]:
    # Before model receipts were committed inside the hook, task writes could outlive the
    # row's close. Its monotonic duration is absent from provider history.
    keys = []
    for item in ancestors:
        if any(
            channel == "messages"
            and isinstance(messages, (list, tuple))
            and any(isinstance(message, AIMessage) for message in messages)
            for _, channel, messages in item.pending_writes or ()
        ):
            namespace = item.config["configurable"]["checkpoint_ns"]
            keys.append((session, namespace, item.metadata.get("step", -1) + 1, 0))
    rows = await record.entries("model_call", keys) if keys else {}
    return [row.key for row in rows.values() if row.state != "closed"]


def _pending(messages: Sequence[BaseMessage]) -> list[ToolCall]:
    newest = next((m for m in reversed(messages) if isinstance(m, AIMessage)), None)
    answered = {m.tool_call_id for m in messages if isinstance(m, ToolMessage)}
    return [call for call in newest.tool_calls if call["id"] not in answered] if newest else []


def _class_of(
    state: StateSnapshot, pending: Sequence[ToolCall], state_backend: bool
) -> ResumeClass:
    if state.interrupts:
        return "waiting"
    if not state.next:
        # Live package snapshots elide tasks whose writes are durable. They still need a
        # graph tick to commit their successor; a terminal checkpoint has no tasks.
        return "at_point" if state.tasks else "ended"
    if "tools" in state.next:
        files = {"ls", "read_file", "write_file", "edit_file", "delete", "glob", "grep"}
        if all(
            c["name"] == "submit_output" or (state_backend and c["name"] in files) for c in pending
        ):
            return "mid_turn"
        return "uncertain"
    if all(
        node in {"model", "__start__"}
        or node.endswith((".before_agent", ".before_model", ".after_model", ".after_agent"))
        for node in state.next
    ):
        return "at_point"
    return "uncertain"


async def _fill(
    history: AsyncIterator[StateSnapshot],
    record: RecordSink,
    missing: list[RecoveredEntry],
    state: StateSnapshot,
) -> None:
    if not missing:
        return
    keys = {(kind, key) for kind, key, _, _ in missing}
    if state.created_at is None:
        raise ValueError("A saved provider checkpoint requires its creation time")
    # Durable pending task writes belong to this checkpoint and can contribute a
    # message to its live view before the successor appears in checkpoint history.
    first_seen = dict.fromkeys(keys, datetime.fromisoformat(state.created_at))
    async for checkpoint in history:
        if not checkpoint.created_at or not checkpoint.values:
            continue
        when = datetime.fromisoformat(checkpoint.created_at)
        for kind, key, _, _ in facts_from_history(checkpoint.values.get("messages", [])):
            entry = kind, key
            if entry in keys:
                # The saver yields ancestors from newest to oldest.
                first_seen[entry] = when
    for kind, key, facts, body in missing:
        await record.open_and_close(
            kind,
            key,
            facts=facts,
            body=body,
            filled_in=True,
            actor=EntryActor("engine", None) if facts.get("role") == "system" else None,
            time=first_seen[kind, key],
        )


async def classify(
    graph: Any,
    config: RunnableConfig,
    spec: SessionSpec,
    ctx: DriveContext,
    *,
    mapper: StreamMapper | None = None,
) -> tuple[ResumeClass, PointHandle | None]:
    """Claim this drive and reconcile the record with its latest durable checkpoint (06 A3)."""
    await graph.checkpointer.claim(ctx.driver, thread_id=config["configurable"]["thread_id"])
    if ctx.driver != (1, 1):
        await ctx.record.abandon_open("worker_lost" if ctx.driver[1] > 1 else "interrupted")
        await ctx.record.flush()
    state: StateSnapshot = await graph.aget_state(config)
    messages = state.values.get("messages", []) if state.values else []
    opening_id = f"mc:opening:{spec.unit.attempt}:{spec.session}"
    if not any(message.id == opening_id for message in messages):
        return "not_started", None
    handle = state.config["configurable"]
    point = PointHandle(
        "provider_checkpoint",
        {key: handle[key] for key in ("thread_id", "checkpoint_ns", "checkpoint_id")},
        None,
    )
    if mapper is not None:
        mapper.point = point
    pending = _pending(messages)
    state_backend = any(
        item.part == "backend" and item.hash == hash_canonical("StateBackend")
        for item in spec.placements
    )
    klass = _class_of(state, pending, state_backend)
    if klass == "waiting" and mapper is not None:
        mapper.wait_id = str(state.interrupts[0].value)
    if klass == "uncertain":
        return klass, point
    resume_calls = (
        klass == "mid_turn"
        or (klass == "waiting" and ctx.release is not None)
        or (
            klass == "at_point"
            and (not state.next or any(n.endswith(".after_model") for n in state.next))
        )
    )
    if resume_calls:
        writer = mapper or StreamMapper(ctx.record)
        for call in pending:
            await writer.pending_call(call)
    missing = await gaps(messages, ctx.record)
    await _fill(graph.aget_state_history(config), ctx.record, missing, state)
    ancestors = await checkpoint_ancestors(graph.checkpointer, state.config)
    point_gaps = await missing_points(ancestors, ctx.record)
    for key, handle_point, when, step in point_gaps:
        await ctx.record.open_and_close(
            "point",
            key,
            filled_in=True,
            time=when,
            facts={
                "kind": handle_point.kind,
                "handle": dict(handle_point.handle),
                "step": step,
                "snapshot": None,
            },
        )
    if klass == "ended" and (missing or point_gaps):
        klass = "ended_unobserved"
    return klass, point
