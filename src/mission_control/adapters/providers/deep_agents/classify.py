"""Recover completed operations from the durable graph messages, by session key."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any, cast

from deepagents.backends.protocol import FileData
from deepagents.middleware.filesystem import _file_data_delta_reducer
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolCall, ToolMessage
from langchain_core.runnables import RunnableConfig
from langgraph.channels.delta import DeltaChannel
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph.message import _messages_delta_reducer
from langgraph.pregel._checkpoint import achannels_from_checkpoint
from langgraph.types import StateSnapshot

from mission_control.adapters.providers.deep_agents.checkpoint_store import config_for
from mission_control.application.ports.provider_port import (
    DriveContext,
    PointHandle,
    SessionRef,
    SessionSpec,
)
from mission_control.domain.engine.canonical_json import hash_canonical, write_canonical
from mission_control.domain.engine.session_wire import ResumeClass
from mission_control.domain.json_value import JsonValue
from mission_control.domain.record.entry_kinds import key_text
from mission_control.domain.record.entry_types import Content, EntryActor, EntryKey, EntryRow

if TYPE_CHECKING:
    from mission_control.application.ports.provider_port import RecordSink

from .mapper import StreamMapper, shell_reply, shell_request, tool_kind

type RecoveredEntry = tuple[str, EntryKey, dict[str, JsonValue], Content]


async def saved_messages(
    saver: BaseCheckpointSaver[int], config: RunnableConfig, *, live: bool = False
) -> list[BaseMessage]:
    return await _saved_channel(saver, config, "messages", list, _messages_delta_reducer, live)


async def saved_files(
    saver: BaseCheckpointSaver[int], config: RunnableConfig, *, live: bool = False
) -> dict[str, FileData]:
    return await _saved_channel(saver, config, "files", dict, _file_data_delta_reducer, live)


async def _saved_channel[T](
    saver: BaseCheckpointSaver[int],
    config: RunnableConfig,
    name: str,
    kind: type[T],
    reducer: Callable[[T, Any], T],
    live: bool,
) -> T:
    saved = await saver.aget_tuple(config)
    if saved is None:
        return kind()
    channels, _ = await achannels_from_checkpoint(
        {name: DeltaChannel(reducer, kind)}, saved.checkpoint, saver=saver, config=saved.config
    )
    channel = channels[name]
    if live:
        # A task's writes can be durable before the graph saves its successor checkpoint.
        channel.update([value for _, key, value in saved.pending_writes or () if key == name])
    return cast(T, channel.get())


def facts_from_history(messages: Sequence[BaseMessage]) -> Iterator[RecoveredEntry]:
    calls: dict[str, ToolCall] = {}
    for message in messages:
        if isinstance(message, ToolMessage):
            call = calls.get(message.tool_call_id)
            if call:
                kind = tool_kind(call["name"])
                if kind == "shell":
                    opened = shell_request(message.tool_call_id, call["args"], None)
                    closed, body = shell_reply(call["args"], message)
                    yield kind, (message.tool_call_id,), {**opened, **closed}, body
                    continue
                arguments = message.response_metadata.get("mc_effective_arguments", call["args"])
                yield (
                    kind,
                    (message.tool_call_id,),
                    {
                        "call_id": message.tool_call_id,
                        **(
                            {"external_usage": message.artifact["mc_metered_usage"]}
                            if kind == "tool_call"
                            and isinstance(message.artifact, dict)
                            and "mc_metered_usage" in message.artifact
                            and message.status != "error"
                            else {}
                        ),
                        "tool": call["name"],
                        "status": "error" if message.status == "error" else "ok",
                    },
                    Content(
                        write_canonical({"arguments": arguments, "result": message.content}),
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
    for kind in dict.fromkeys(entry[0] for entry in entries):
        keys = [entry[1] for entry in entries if entry[0] == kind]
        if keys:
            has.update(await record.entries(kind, keys))
    return [
        entry
        for entry in entries
        if (row := has.get(key_text(entry[0], entry[1]))) is None or row.state != "closed"
    ]


@dataclass(frozen=True)
class CheckpointAncestor:
    handle: dict[str, str]
    time: datetime
    step: int
    opening_ids: tuple[str, ...]
    model_write: bool


async def checkpoint_ancestors(
    saver: BaseCheckpointSaver[int], head: RunnableConfig
) -> list[CheckpointAncestor]:
    # A thread can contain newer checkpoints on a sibling branch. Fetch each exact parent
    # and discard its decoded payload before reading another, including out-of-line blobs.
    lineage = []
    cursor: RunnableConfig | None = head
    while cursor is not None:
        item = await saver.aget_tuple(cursor)
        if item is None:
            raise ValueError("Checkpoint ancestry missing a referenced checkpoint")
        opening_ids = []
        model_write = False
        for _, channel, messages in item.pending_writes or ():
            if channel == "messages" and isinstance(messages, (tuple, list)):
                for message in messages:
                    if isinstance(message, AIMessage):
                        model_write = True
                    elif isinstance(message, HumanMessage) and (message.id or "").startswith(
                        "mc:opening:"
                    ):
                        opening_ids.append(str(message.id))
        handle = item.config["configurable"]
        lineage.append(
            CheckpointAncestor(
                {k: handle[k] for k in ("thread_id", "checkpoint_ns", "checkpoint_id")},
                datetime.fromisoformat(item.checkpoint["ts"]),
                item.metadata.get("step", -1),
                tuple(opening_ids),
                model_write,
            )
        )
        cursor = item.parent_config
    lineage.reverse()
    return lineage


async def destination_history(
    saver: BaseCheckpointSaver[int],
    config: RunnableConfig,
    messages: Sequence[BaseMessage],
    ancestors: list[CheckpointAncestor],
) -> tuple[Sequence[BaseMessage], list[CheckpointAncestor], list[CheckpointAncestor]]:
    """The receipt at the split references the source history without rebilling or replaying it."""
    anchor = config.get("metadata", {}).get("mc_fork_anchor")
    if not isinstance(anchor, str):
        return messages, ancestors, ancestors
    split = next((i for i, c in enumerate(ancestors) if c.handle["checkpoint_id"] == anchor), None)
    if split is None:
        raise ValueError("Fork prefix is absent from the destination checkpoint ancestry")
    baseline = await saved_messages(saver, {"configurable": dict(ancestors[split].handle)})
    inherited = {m.id for m in baseline if m.id is not None}
    frontier = config.get("metadata", {}).get("mc_copied_frontier")
    if isinstance(frontier, dict):
        for namespace, checkpoint in frontier.items():
            if namespace and isinstance(checkpoint, str):
                nested = config_for(config["configurable"]["thread_id"], namespace, checkpoint)
                inherited.update(
                    m.id for m in await saved_messages(saver, nested) if m.id is not None
                )
    return [m for m in messages if m.id not in inherited], ancestors[split + 1 :], ancestors[split:]


async def missing_points(
    ancestors: Sequence[CheckpointAncestor], record: RecordSink
) -> list[tuple[EntryKey, PointHandle, datetime, int]]:
    keys = [(item.handle["checkpoint_ns"], item.handle["checkpoint_id"]) for item in ancestors]
    existing = await record.entries("point", keys) if keys else {}
    missing: list[tuple[EntryKey, PointHandle, datetime, int]] = []
    for key, item in zip(keys, ancestors, strict=True):
        row = existing.get(key_text("point", key))
        if row is None or row.state != "closed":
            point = PointHandle("provider_checkpoint", item.handle, None)
            missing.append((key, point, item.time, item.step))
    return missing


async def unclosed_model_receipts(
    ancestors: Sequence[CheckpointAncestor],
    session: SessionRef,
    record: RecordSink,
    *,
    inherited_opening: bool = False,
) -> list[str]:
    # Copied history can include an earlier session's model writes. A session owns
    # the calls after its own opening reached the selected branch.
    opening = f"mc:opening:{session.unit.attempt}:{session.session}"
    owned = inherited_opening
    keys: list[EntryKey] = []
    for item in ancestors:
        owned = owned or opening in item.opening_ids
        if owned and item.model_write:
            keys.append((session.session, item.handle["checkpoint_ns"], item.step + 1, 0))
    rows = await record.entries("model_call", keys) if keys else {}
    expected = (key_text("model_call", key) for key in keys)
    return [text for text in expected if (row := rows.get(text)) is None or row.state != "closed"]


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
    get_state: Callable[[RunnableConfig], Awaitable[StateSnapshot]],
    ancestors: Sequence[CheckpointAncestor],
    record: RecordSink,
    missing: list[RecoveredEntry],
    state: StateSnapshot,
    sandbox: str | None = None,
) -> None:
    if not missing:
        return
    keys = {(kind, key) for kind, key, _, _ in missing}
    if state.created_at is None:
        raise ValueError("A saved provider checkpoint requires its creation time")
    # Durable pending task writes belong to this checkpoint and can contribute a
    # message to its live view before the successor appears in checkpoint history.
    first_seen = dict.fromkeys(keys, datetime.fromisoformat(state.created_at))
    for ancestor in reversed(ancestors[:-1]):
        checkpoint = await get_state({"configurable": ancestor.handle})
        if not checkpoint.created_at or not checkpoint.values:
            continue
        when = datetime.fromisoformat(checkpoint.created_at)
        for kind, key, _, _ in facts_from_history(checkpoint.values.get("messages", [])):
            entry = kind, key
            if entry in keys:
                # Visit only ancestors of this head, from newest to oldest.
                first_seen[entry] = when
    for kind, key, facts, body in missing:
        if kind == "shell":
            # Unlike other calls, shell requires bodies in both phases.
            await record.open(
                kind,
                key,
                facts={
                    "call_id": facts["call_id"],
                    "sandbox": sandbox or "",
                    "timeout_seconds": facts["timeout_seconds"],
                },
                body=Content(json.loads(body.data)["command"].encode(), "text/plain"),
                filled_in=True,
                time=first_seen[kind, key],
            )
            await record.close(
                kind,
                key,
                facts={"exit_code": facts["exit_code"], "truncated": facts["truncated"]},
                body=body,
            )
            continue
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
    selection = config.get("metadata", {}).get("mc_resume_selection")
    if selection is not None:
        handle = config["configurable"]
        thread, namespace, origin = (
            handle[k] for k in ("thread_id", "checkpoint_ns", "checkpoint_id")
        )
        # A serialized ref from before selection IDs used the logical drive number in
        # its marker. Its retry continues there until the first new-format checkpoint.
        legacy = None
        if "selection_id" not in spec.ref.handle and ctx.driver[1] > 1:
            legacy = f"{ctx.driver[0]}:{thread}:{namespace}:{origin}"
        if await graph.checkpointer.selection.begin(thread, namespace, selection, legacy):
            handle.pop("checkpoint_id", None)
    state: StateSnapshot = await graph.aget_state(config)
    messages = state.values.get("messages", []) if state.values else []
    opening_session = config.get("metadata", {}).get("mc_source_session", spec.session)
    opening_id = f"mc:opening:{spec.unit.attempt}:{opening_session}"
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
    frontier = config.get("metadata", {}).get("mc_copied_frontier")
    if isinstance(frontier, dict) and frontier.get("") == handle["checkpoint_id"]:
        # Only the actual unfinished enclosing task selected for this native seed
        # may continue through an otherwise unfamiliar subgraph node.
        if len(state.tasks) == 1 and f"{state.tasks[0].name}:{state.tasks[0].id}" in frontier:
            if klass == "uncertain":
                klass = "at_point"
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
    ancestors = await checkpoint_ancestors(graph.checkpointer, state.config)
    own_messages, ancestors, _ = await destination_history(
        graph.checkpointer, config, messages, ancestors
    )
    missing = await gaps(own_messages, ctx.record)
    if mapper is not None and klass == "waiting" and ancestors:
        mapper.release_anchor = ancestors[0].handle["checkpoint_id"]
    await _fill(
        graph.aget_state, ancestors, ctx.record, missing, state, mapper.sandbox if mapper else None
    )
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
