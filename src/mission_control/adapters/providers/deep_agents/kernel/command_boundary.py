import asyncio
import base64
from typing import Any

from langchain.agents.middleware import AgentMiddleware
from langchain.agents.middleware.types import AgentState
from langchain_core.messages import HumanMessage, ToolMessage
from langgraph.config import get_config
from langgraph.prebuilt.tool_node import ToolCallRequest
from langgraph.runtime import Runtime

from mission_control.adapters.providers.deep_agents.delivery import read_input, workspace_path
from mission_control.adapters.providers.deep_agents.input_receipts import (
    record_open,
    verify_placement,
)
from mission_control.adapters.providers.deep_agents.kernel.hook_types import ToolHandler, ToolResult
from mission_control.adapters.providers.deep_agents.kernel.keeper_slot import relay_window
from mission_control.adapters.providers.deep_agents.run_context import CURRENT_RUN, RunContext
from mission_control.adapters.providers.deep_agents.session_files import (
    backend_of,
    place_files,
    session_file,
)
from mission_control.adapters.providers.deep_agents.session_files import (
    workspace_files as workspace_files_of,
)
from mission_control.adapters.providers.deep_agents.workspace_layout import TOOL_CALL_ID
from mission_control.application.ports.provider_port import KeepBlock
from mission_control.domain.json_value import JsonValue
from mission_control.domain.record.entry_types import Content, EntryActor


class CommandBoundaryMiddleware(AgentMiddleware):
    async def awrap_tool_call(self, request: ToolCallRequest, handler: ToolHandler) -> ToolResult:
        run = CURRENT_RUN.get(None)
        notebook = getattr(run, "notebook", None)
        if notebook and run and run.workspace_generation and run.notebook_epoch is not None:
            await asyncio.to_thread(
                notebook.require_agent, run.workspace_generation, run.notebook_epoch
            )
        token = TOOL_CALL_ID.set(request.tool_call.get("id"))
        try:
            result = await handler(request)
        finally:
            TOOL_CALL_ID.reset(token)
        call = request.tool_call
        if call["name"] in {"read_file", "open_reference"} and call["id"]:
            messages = (
                [result]
                if isinstance(result, ToolMessage)
                else (result.update.get("messages", []) if isinstance(result.update, dict) else [])
            )
            for message in messages:
                if (
                    isinstance(message, ToolMessage)
                    and message.tool_call_id == call["id"]
                    and message.status != "error"
                    and message.content
                    and not (
                        isinstance(message.content, str)
                        and message.content.startswith(("Error:", "Permission denied"))
                    )
                ):
                    args = message.response_metadata.get("mc_effective_arguments", call["args"])
                    if call["name"] == "read_file" and args.get("limit") is not None:
                        try:
                            if int(args["limit"]) <= 0:
                                continue
                        except (ValueError, TypeError, OverflowError):
                            continue
                    run = CURRENT_RUN.get()
                    opened = args.get("file_path", args.get("reference"))
                    held = request.state.get("files", {})
                    if backend_of(run.spec.native) is not None and isinstance(opened, str):
                        found = await session_file(run, request.state, opened)
                        held = {opened: found} if found is not None else {}
                    await record_open(
                        run,
                        call["name"],
                        opened,
                        call["id"],
                        held,
                        request.state.get("messages", []),
                        result_content=message.content,
                    )
        return result

    async def abefore_model(
        self, state: AgentState[Any], runtime: Runtime[Any]
    ) -> dict[str, Any] | None:
        return await command_updates(
            CURRENT_RUN.get(), state, get_config()["metadata"]["langgraph_step"]
        )


async def command_updates(
    run: RunContext, state: AgentState[Any], step: int
) -> dict[str, Any] | None:
    await verify_placement(run, state)
    messages = state.get("messages", [])
    known = [
        m.id.removeprefix("mc:command:")
        for m in messages
        if isinstance(m, HumanMessage) and m.id and m.id.startswith("mc:command:")
    ]
    boundary = await run.ctx.mailbox.at_boundary(f"before_model:{step}", known)
    if boundary.run != "active":
        run.control.request_drain("paused")
        return None
    notebook = getattr(run, "notebook", None)
    if notebook and run.workspace_generation and "/sub:" not in run.spec.unit.address:
        unit = run.spec.unit
        target = {
            "tenant": str(unit.tenant),
            "run_id": str(unit.run_id),
            "address": unit.address,
            "attempt": unit.attempt,
            "generation": run.spec.session,
        }
        backend = backend_of(run.spec.native)
        workspace_files = await workspace_files_of(backend) if backend else state.get("files", {})
        if not isinstance(workspace_files, dict):
            raise ValueError("The provider workspace files must be a mapping")
        files_for_notebook = {k: v for k, v in workspace_files.items() if workspace_path(k)}
        run.notebook_epoch = await asyncio.to_thread(
            notebook.observe,
            run.workspace_generation,
            target,
            files_for_notebook,
            run.notebook_epoch,
        )
    updates = []
    files = {}
    for addition in boundary.additions:
        if addition.kind == "relay":
            block = KeepBlock("Remaining outputs: " + ", ".join(run.ctx.outputs.owed()))
            await relay_window(run, messages, block, len(messages), "command")
            continue
        if addition.kind == "interrupt":
            run.control.request_drain("interrupted")
        lines = [addition.text] if addition.text else []
        refs: dict[str, JsonValue] = {}
        for name, digest in addition.files:
            path = f"/.mc/additions/{addition.digest.removeprefix('sha256:')}/{name}"
            raw = await read_input(run.custody, run.spec.unit.tenant, digest)
            try:
                files[path] = {"content": raw.decode(), "encoding": "utf-8"}
            except UnicodeDecodeError:
                files[path] = {"content": base64.b64encode(raw).decode(), "encoding": "base64"}
            refs[path] = {"binding": name, "hash": digest, "command": addition.digest}
            lines.append(f"File {name}: {path}")
        identity = f"mc:command:{addition.received}"
        text = "\n".join(lines)
        await run.ctx.record.open_and_close(
            "addition",
            (int(addition.received),),
            facts={
                "received": int(addition.received),
                "sender": addition.sender,
                "digest": addition.digest,
                "files": refs,
                "boundary": f"before_model:{step}",
            },
        )
        await run.ctx.record.open_and_close(
            "message",
            (identity,),
            facts={"message_id": identity, "role": addition.sender_kind, "chars": len(text)},
            body=Content(text.encode(), "text/plain"),
            actor=EntryActor(addition.sender_kind, addition.sender),
        )
        updates.append(
            HumanMessage(
                content=text,
                id=identity,
                additional_kwargs={"mc_files": refs, "mc_sender": addition.sender},
            )
        )
    if not updates:
        return None
    backend = backend_of(run.spec.native)
    if backend is not None and files:
        await place_files(backend, files)
        files = {}
    await run.ctx.record.flush()
    return {"messages": updates, **({"files": files} if files else {})}
