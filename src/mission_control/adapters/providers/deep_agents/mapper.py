"""Map the pinned v2 stream parts into the session's record."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from time import monotonic_ns
from typing import TYPE_CHECKING, Any

from langchain_core.messages import AIMessage, AIMessageChunk, ToolCall, ToolMessage

from mission_control.application.ports.provider_port import PointHandle
from mission_control.domain.engine.canonical_json import write_canonical
from mission_control.domain.record.entry_types import Content

if TYPE_CHECKING:
    from mission_control.application.ports.provider_port import RecordSink


def tool_kind(name: str) -> str:
    if name == "task":
        return "subagent_call"
    if name in {
        "shell",
        "file_read",
        "file_edit",
        "web_search",
        "web_read",
        "knowledge_read",
        "knowledge_write",
    }:
        return name
    return "tool_call"


@dataclass
class PendingCall:
    kind: str
    started: int
    arguments: dict[str, Any] | None = None


class StreamMapper:
    def __init__(self, sink: RecordSink, namespace: str = "") -> None:
        self.sink = sink
        self.namespace = namespace
        self.pending: set[str] = set()
        self.calls: dict[str, PendingCall] = {}
        self.point: PointHandle | None = None
        self.wait_id: str | None = None
        self.release_anchor: str | None = None

    async def _open_call(self, identity: str, tool: str) -> PendingCall:
        if identity not in self.calls:
            kind = tool_kind(tool)
            await self.sink.open(kind, (identity,), facts={"call_id": identity, "tool": tool})
            self.calls[identity] = PendingCall(kind, monotonic_ns())
        return self.calls[identity]

    async def pending_call(self, call: ToolCall) -> None:
        if identity := call.get("id"):
            pending = await self._open_call(identity, call["name"])
            pending.arguments = call["args"]

    async def close_message(self, message: AIMessage) -> None:
        if not message.id or message.id not in self.pending or isinstance(message, AIMessageChunk):
            return
        text = "".join(
            block["text"] if block["type"] == "text" else block.get("refusal", "")
            for block in message.content_blocks
            if block["type"] in ("text", "refusal")
        )
        await self.sink.close(
            "message",
            (message.id,),
            facts={"chars": len(text)},
            body=Content(text.encode(), "text/plain"),
        )
        self.pending.remove(message.id)

    async def _updates(self, updates: Mapping[str, Any]) -> None:
        for node in ("model", "tools"):
            update = updates.get(node)
            if not isinstance(update, Mapping):
                continue
            for message in update.get("messages", ()):
                if isinstance(message, AIMessage):
                    await self.close_message(message)
                    for call in message.tool_calls:
                        await self.pending_call(call)
                elif isinstance(message, ToolMessage):
                    pending = self.calls.pop(message.tool_call_id, None)
                    if pending is None:
                        continue
                    payload = write_canonical(
                        {"arguments": pending.arguments, "result": message.content}
                    )
                    await self.sink.close(
                        pending.kind,
                        (message.tool_call_id,),
                        facts={
                            "status": "error" if message.status == "error" else "ok",
                            "duration_ms": (monotonic_ns() - pending.started) // 1_000_000,
                        },
                        body=Content(payload, "application/json"),
                    )

    async def part(self, part: Mapping[str, Any]) -> None:
        data = part["data"]
        if part["type"] == "updates":
            await self._updates(data)
        elif part["type"] == "checkpoints":
            handle = data["config"]["configurable"]
            handle = {k: handle[k] for k in ("thread_id", "checkpoint_ns", "checkpoint_id")}
            namespace, checkpoint = handle["checkpoint_ns"], handle["checkpoint_id"]
            step = data.get("metadata", {}).get("step", -1)
            point = PointHandle("provider_checkpoint", handle, None)
            if namespace == self.namespace:
                self.point = point
            await self.sink.open_and_close(
                "point",
                (namespace, checkpoint),
                facts={"kind": point.kind, "handle": handle, "step": step, "snapshot": None},
            )
            await self.sink.flush()
        elif part["type"] == "messages":
            chunk, _metadata = data
            if not isinstance(chunk, AIMessageChunk) or not chunk.id:
                return
            for fragment in chunk.tool_call_chunks:
                identity, name = fragment.get("id"), fragment.get("name")
                if identity and name:
                    await self._open_call(identity, name)
            if chunk.id not in self.pending:
                await self.sink.open(
                    "message", (chunk.id,), facts={"message_id": chunk.id, "role": "agent"}
                )
                self.pending.add(chunk.id)
