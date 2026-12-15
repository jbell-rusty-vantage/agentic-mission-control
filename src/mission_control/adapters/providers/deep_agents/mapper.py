"""Map the pinned v2 stream parts into the session's record."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from time import monotonic_ns
from typing import TYPE_CHECKING, Any

from langchain_core.messages import AIMessage, AIMessageChunk, ToolCall, ToolMessage

from mission_control.application.ports.provider_port import PointHandle
from mission_control.domain.agents.agent_configuration import ConfigSkill
from mission_control.domain.engine.canonical_json import write_canonical
from mission_control.domain.json_value import JsonValue
from mission_control.domain.record.entry_types import CatalogUse, Content, EntryCause
from mission_control.domain.sandbox.sandbox_rules import DEFAULT_COMMAND_SECONDS

if TYPE_CHECKING:
    from mission_control.application.ports.provider_port import RecordSink


def tool_kind(name: str) -> str:
    if name == "task":
        return "subagent_call"
    if name == "execute":  # 10, 7.11: a command in the sandbox is a `shell` entry
        return "shell"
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


def shell_request(
    identity: str, arguments: Mapping[str, Any], sandbox: str | None
) -> dict[str, JsonValue]:
    """Build the shell opening shared by streamed calls and checkpoint recovery."""
    return {
        "call_id": identity,
        "sandbox": sandbox or "",
        "timeout_seconds": int(arguments.get("timeout") or DEFAULT_COMMAND_SECONDS),
    }


def shell_reply(
    arguments: Mapping[str, Any], message: ToolMessage
) -> tuple[dict[str, JsonValue], Content]:
    """Keep the command alongside the output because the close replaces the opening body."""
    artifact = message.artifact if isinstance(message.artifact, dict) else {}
    return {
        "exit_code": artifact.get("exit_code") if message.status != "error" else None,
        "truncated": bool(artifact.get("truncated", False)),
    }, Content(
        write_canonical(
            {"command": str(arguments.get("command", "")), "output": str(message.content)}
        ),
        "application/json",
    )


@dataclass
class PendingCall:
    kind: str
    started: int
    tool: str
    arguments: dict[str, Any] | None = None


class StreamMapper:
    def __init__(
        self,
        sink: RecordSink,
        namespace: str = "",
        skills: Sequence[ConfigSkill] = (),
        session: int | None = None,
    ) -> None:
        self.sink = sink
        self.session = session
        self.namespace = namespace
        self.skills = {f"/skills/{s.name}/SKILL.md": s for s in skills}
        self.reasoning: set[str] = set()
        self.pending: set[str] = set()
        self.calls: dict[str, PendingCall] = {}
        self.point: PointHandle | None = None
        self.wait_id: str | None = None
        self.release_anchor: str | None = None
        self.sandbox: str | None = None

    async def _open_call(
        self, identity: str, tool: str, model_step: int | None = None
    ) -> PendingCall | None:
        if tool == "execute" and identity not in self.calls:
            return None  # opened with its command, by `pending_call`
        if identity not in self.calls:
            kind = tool_kind(tool)
            facts = {"call_id": identity, "tool": tool}
            if self.session is not None and model_step is not None:
                cause = EntryCause("entry", entry=("model_call", (self.session, "", model_step, 0)))
                await self.sink.open(kind, (identity,), facts=facts, cause=cause)
            else:
                await self.sink.open(kind, (identity,), facts=facts)
            self.calls[identity] = PendingCall(kind, monotonic_ns(), tool)
        return self.calls[identity]

    async def pending_call(self, call: ToolCall, *, registered: bool = True) -> None:
        """Record dispatch, keeping invalid child tool attempts separate from delegations."""
        identity = call.get("id")
        if not identity:
            return
        if not registered:
            await self.sink.open(
                "tool_call", (identity,), facts={"call_id": identity, "tool": call["name"]}
            )
            self.calls[identity] = PendingCall(
                "tool_call", monotonic_ns(), call["name"], call["args"]
            )
            return
        if call["name"] == "execute" and identity not in self.calls:
            args = call["args"]
            await self.sink.open(
                "shell",
                (identity,),
                facts=shell_request(identity, args, self.sandbox),
                body=Content(str(args.get("command", "")).encode(), "text/plain"),
            )
            self.calls[identity] = PendingCall("shell", monotonic_ns(), "execute", args)
            return
        pending = await self._open_call(identity, call["name"])
        if pending is not None:
            pending.arguments = call["args"]

    async def open_message(self, identity: str) -> None:
        """Open a streamed message or a complete child reply exactly once."""
        if identity not in self.pending:
            await self.sink.open(
                "message", (identity,), facts={"message_id": identity, "role": "agent"}
            )
            self.pending.add(identity)

    async def close_message(self, message: AIMessage) -> None:
        if not message.id or isinstance(message, AIMessageChunk):
            return
        reason = "".join(
            b.get("reasoning", "") for b in message.content_blocks if b["type"] == "reasoning"
        )
        if reason or message.id in self.reasoning:
            if message.id not in self.reasoning:
                await self.sink.open("reasoning", (message.id,), facts={"message_id": message.id})
            await self.sink.close(
                "reasoning",
                (message.id,),
                facts={"chars": len(reason)},
                body=Content(reason.encode(), "text/plain; charset=utf-8"),
            )
            self.reasoning.discard(message.id)

        if message.id not in self.pending:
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
                    await self.close_tool(message)

    async def close_tool(self, message: ToolMessage) -> None:
        """Pair a streamed or directly dispatched tool result with its opening."""
        pending = self.calls.pop(message.tool_call_id, None)
        if pending is None:
            return
        arguments = message.response_metadata.get("mc_effective_arguments", pending.arguments)
        if pending.kind == "shell":
            facts, body = shell_reply(pending.arguments or {}, message)
            await self.sink.close("shell", (message.tool_call_id,), facts=facts, body=body)
            return
        payload = write_canonical({"arguments": arguments, "result": message.content})
        await self.sink.close(
            pending.kind,
            (message.tool_call_id,),
            facts={
                "status": "error" if message.status == "error" else "ok",
                **(
                    {"external_usage": message.artifact["mc_metered_usage"]}
                    if isinstance(message.artifact, dict)
                    and "mc_metered_usage" in message.artifact
                    and message.status != "error"
                    else {}
                ),
                "duration_ms": (monotonic_ns() - pending.started) // 1_000_000,
            },
            body=Content(payload, "application/json"),
        )

        if (
            pending.tool == "read_file"
            and message.status != "error"
            and message.content
            and not str(message.content).startswith(("Error:", "Permission denied"))
        ):
            path = (arguments or {}).get("file_path")
            skill = self.skills.get(path) if isinstance(path, str) else None
            if skill:
                await self.sink.open_and_close(
                    "skill_loaded",
                    (message.tool_call_id,),
                    facts={"skill": skill.ref, "call_id": message.tool_call_id},
                    uses=(CatalogUse(skill.ref, skill.hash),),
                )

    async def part(self, part: Mapping[str, Any]) -> None:
        # Native task streams belong to ChildRecordMiddleware. Checkpoints still
        # belong to the enclosing graph's durable recovery tree.
        if part["type"] in {"messages", "updates"} and any(
            node.startswith("tools:") for node in part.get("ns", ())
        ):
            return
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
            if chunk.id not in self.reasoning and any(
                b["type"] == "reasoning" for b in chunk.content_blocks
            ):
                await self.sink.open("reasoning", (chunk.id,), facts={"message_id": chunk.id})
                self.reasoning.add(chunk.id)
            for fragment in chunk.tool_call_chunks:
                identity, name = fragment.get("id"), fragment.get("name")
                if identity and name:
                    await self._open_call(identity, name, _metadata.get("langgraph_step"))
            await self.open_message(chunk.id)
