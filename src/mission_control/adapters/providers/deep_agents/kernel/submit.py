"""Record an output before the agent can observe its tool response."""

import base64
from collections.abc import Mapping
from importlib.resources import files
from typing import Any, cast

import yaml
from deepagents.backends.protocol import FileData
from deepagents.backends.utils import file_data_to_string
from langchain.agents.middleware import AgentMiddleware, hook_config
from langchain.agents.middleware.types import AgentState
from langchain_core.messages import ToolMessage
from langchain_core.tools import StructuredTool
from langchain_core.utils.json_schema import dereference_refs
from langgraph.prebuilt.tool_node import ToolCallRequest
from langgraph.runtime import Runtime

from mission_control.adapters.providers.deep_agents.code_change import verify_change
from mission_control.adapters.providers.deep_agents.kernel.hook_types import ToolHandler, ToolResult
from mission_control.adapters.providers.deep_agents.run_context import CURRENT_RUN, RunContext
from mission_control.adapters.providers.deep_agents.script_hold import wait_for_hold
from mission_control.adapters.providers.deep_agents.session_files import session_file
from mission_control.application.ports.blob_custody_port import BlobTooLarge
from mission_control.application.ports.provider_port import SubmitAnswer
from mission_control.domain.agents.agent_configuration import WorkerConfiguration, uses_row_schema
from mission_control.domain.engine.canonical_json import (
    Hash,
    encode_value,
    hash_bytes,
    hash_canonical,
    write_canonical,
)
from mission_control.domain.engine.compiler.compile_types import ProviderSchemaSubset, Schema
from mission_control.domain.engine.compiler.contracts.contract_resolver import ContractResolver
from mission_control.domain.engine.compiler.findings import Refusal, Remedy, make_fingerprint
from mission_control.domain.engine.compiler.manifest_types import JsonPointer, Ref
from mission_control.domain.json_value import JsonValue
from mission_control.domain.record.entry_types import BodyPointer, Content, StoredBody
from mission_control.domain.surface.edge_types import TenantId


def file_bytes(file: FileData) -> bytes:
    content = file_data_to_string(file)
    return (
        base64.b64decode(content, validate=True)
        if file.get("encoding") == "base64"
        else content.encode()
    )


def refused(name: str, reason: str, message: str, digest: Hash) -> SubmitAnswer:
    refusal = Refusal(
        "OUTPUT_INVALID",
        reason,
        JsonPointer("/value"),
        name,
        message,
        True,
        Remedy(message),
        "06#s5-submit",
        "fixable",
        make_fingerprint("OUTPUT_INVALID", reason, "/value", digest),
    )
    return SubmitAnswer("refused", {}, (refusal,))


async def submit_value(
    run: RunContext,
    request: ToolCallRequest,
    name: str,
    call_id: str,
    value: JsonValue,
    stated: Mapping[str, JsonValue],
) -> tuple[SubmitAnswer, StoredBody | None]:
    contract = next((c for c in run.cfg.outputs if c.name == name and not c.standard), None)
    media = contract.media_type if contract else None
    verified_form = None
    if contract and contract.form == "code_change":
        path = value.get("patch") if isinstance(value, dict) else None
        file = await session_file(run, request.state, path)
        if file is None or not isinstance(value, dict):
            return refused(
                name, "form", "Submit a workspace patch and pinned base.", hash_canonical(value)
            ), None
        try:
            change = await verify_change(run, value, file_bytes(file))
        except ValueError as error:
            return refused(name, "form", str(error), hash_canonical(value)), None
        data, media, verified_form = write_canonical(change), "application/json", "code_change"
    elif contract and contract.form == "receipt":
        evidence = None
        if isinstance(value, dict) and set(value) == {"source", "revision", "target"}:
            source, ordinal, target = value["source"], value["revision"], value["target"]
            if (
                isinstance(source, str)
                and type(ordinal) is int
                and 0 < ordinal < 2**31
                and isinstance(target, str)
            ):
                evidence = await run.ctx.outputs.resolve_receipt(source, ordinal, target)
        if evidence is None:
            return refused(
                name,
                "unverified_origin",
                "Choose a committed operation of this attempt.",
                hash_canonical(value),
            ), None
        data, media, verified_form = write_canonical(dict(evidence)), "application/json", "receipt"
    elif contract and contract.form == "file":
        file = await session_file(run, request.state, value)
        if file is None:
            return refused(
                name, "form", "Submit an existing file path.", hash_canonical(value)
            ), None
        data, media = file_bytes(file), media or "application/octet-stream"
    elif contract and contract.form == "text":
        if not isinstance(value, str) or not value:
            return refused(name, "form", "Submit nonempty text.", hash_canonical(value)), None
        data, media = value.encode(), media or "text/plain"
    else:
        data, media = write_canonical(value), media or "application/json"
    try:
        digest = await run.custody.put(TenantId(run.spec.unit.tenant), data, media)
    except BlobTooLarge:
        return refused(name, "too_large", "Submit fewer bytes.", hash_canonical(value)), None
    if verified_form:
        result = await run.ctx.outputs.submit(
            call_id, name, digest, len(data), stated, data, verified_form=verified_form
        )
    else:
        result = await run.ctx.outputs.submit(call_id, name, digest, len(data), stated, data)
    return result, StoredBody(digest, len(data), media)


def submit_tool(cfg: WorkerConfiguration) -> StructuredTool:
    async def submit_output(output: str, value: object, stated: dict[str, JsonValue]) -> str:
        raise RuntimeError("submission dispatched outside its middleware")

    declared = [o for o in cfg.outputs if not o.standard]
    row = files("mission_control.domain.search").joinpath("table_data/providers/deep_agents.yaml")
    subset = ProviderSchemaSubset(
        Ref(cfg.provider), frozenset(yaml.safe_load(row.read_bytes())["schema_subset"])
    )
    forms = []
    for output in declared:
        if output.schema is not None:
            body = cast(Mapping[str, object], encode_value(output.schema.document))
            source = Schema(output.schema.ref, hash_canonical(body), body)
            form = ContractResolver().lower_schema(source, subset).document
            if "$defs" in form:
                # Each admitted output owns a separate root and may reuse definition names.
                # Resolve its local pointers before embedding the form in the tool schema.
                form = dereference_refs(dict(form))
                form.pop("$defs", None)
        elif output.form == "receipt":
            form = {
                "type": "object",
                "properties": {
                    "source": {"type": "string"},
                    "revision": {"type": "integer", "minimum": 1},
                    "target": {"type": "string"},
                },
                "required": ["source", "revision", "target"],
                "additionalProperties": False,
            }
        elif output.form == "code_change":
            form = {
                "type": "object",
                "properties": {
                    "base_tree": {"type": "string"},
                    "repository": {"type": "string"},
                    "patch": {"type": "string"},
                    "patch_hash": {"type": "string"},
                    "paths": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["base_tree", "repository", "patch", "patch_hash", "paths"],
                "additionalProperties": False,
            }
        else:
            form = {"type": "string"}
        if uses_row_schema(output):
            form = {"type": "array", "items": form}
        if form not in forms:
            forms.append(form)
    schema = {
        "type": "object",
        "properties": {
            "output": {"type": "string", "enum": [o.name for o in declared]},
            "value": {"anyOf": forms},
            "stated": {"type": "object"},
        },
        "required": ["output", "value", "stated"],
    }
    return StructuredTool.from_function(
        coroutine=submit_output,
        name="submit_output",
        description="Submit a declared output with its value and stated facts.",
        args_schema=schema,
    )


class SubmitMiddleware(AgentMiddleware):
    def __init__(self, cfg: WorkerConfiguration) -> None:
        self.tools = [submit_tool(cfg)]

    @hook_config(can_jump_to=["end"])
    async def abefore_model(
        self, state: AgentState[Any], runtime: Runtime[Any]
    ) -> dict[str, Any] | None:
        newest = state["messages"][-1]
        if (
            isinstance(newest, ToolMessage)
            and newest.name == "submit_output"
            and newest.content == "recorded"
            and not CURRENT_RUN.get().ctx.outputs.owed()
        ):
            return {"jump_to": "end"}
        return None

    async def awrap_tool_call(self, request: ToolCallRequest, handler: ToolHandler) -> ToolResult:
        if request.tool_call["name"] != "submit_output":
            return await handler(request)
        model = vars(CURRENT_RUN.get().spec.native)["mc_model"]
        if not getattr(model, "hold_dir", None):
            return await self._submit(request, handler)
        call_id = request.tool_call["id"]
        if not call_id:
            raise ValueError("a scripted hold requires a tool call id")
        number = int(call_id.split("_")[1])
        hold = model.reply_at(number).hold
        await wait_for_hold(model.hold_dir, hold, "before_tool", "submit_output")
        reply = await self._submit(request, handler)
        await wait_for_hold(model.hold_dir, hold, "after_tool", "submit_output")
        return reply

    async def _submit(self, request: ToolCallRequest, handler: ToolHandler) -> ToolResult:
        call = request.tool_call
        if call["name"] != "submit_output":
            return await handler(request)
        run = CURRENT_RUN.get()
        ctx = run.ctx
        name = call["args"]["output"]
        call_id = call["id"]
        if not call_id:
            raise ValueError("a submit call must have an id")
        value = call["args"]["value"]
        source_hash = None
        form = next((o.form for o in run.cfg.outputs if o.name == name), None)
        path = (
            value
            if form == "file"
            else value.get("patch")
            if form == "code_change" and isinstance(value, dict)
            else None
        )
        if isinstance(path, str):
            source = await session_file(run, request.state, path)
            if source is not None:
                source_hash = hash_bytes(file_bytes(source))
        request_hash = hash_canonical({"arguments": call["args"], "file_hash": source_hash})
        previous = await ctx.entries("output_submitted", [(call_id,)])
        for row in previous.values():
            if row.state == "closed":
                if row.facts.get("name") != name or (
                    "request_hash" in row.facts and row.facts["request_hash"] != request_hash
                ):
                    return ToolMessage(
                        content=write_canonical(
                            {
                                "code": "OUTPUT_KEY_CONFLICT",
                                "field": "operation_id",
                                "retryable": False,
                                "operation_id": call_id,
                            }
                        ).decode(),
                        tool_call_id=call_id,
                        name="submit_output",
                        status="error",
                    )
                if row.kind != "output_submitted" and row.body is None:
                    raise ValueError("a refused output must have a body")
                return ToolMessage(
                    content="recorded"
                    if row.kind == "output_submitted"
                    else (
                        row.inline
                        or await run.custody.get(
                            TenantId(run.spec.unit.tenant), cast(BodyPointer, row.body).hash
                        )
                    ).decode(),
                    tool_call_id=call_id,
                    name="submit_output",
                )
        answer, stored = await submit_value(
            run, request, name, call_id, call["args"]["value"], call["args"]["stated"]
        )
        if answer.outcome == "recorded":
            contract = next(o for o in run.cfg.outputs if o.name == name and not o.standard)
            await ctx.record.open_and_close(
                "output_submitted",
                (call_id,),
                facts={
                    "name": name,
                    "request_hash": request_hash,
                    "facts": dict(answer.facts),
                    "contract": {
                        "hash": hash_canonical(contract),
                        "stated": call["args"]["stated"],
                        "checks": [dict(check) for check in answer.checks],
                        "candidate_registration": getattr(contract, "candidate_registration", None),
                    },
                },
                body=stored,
            )
            reply = "recorded"
        else:
            errors = write_canonical(encode_value(answer.refusals))
            await ctx.record.open_and_close(
                "output_refused",
                (call_id,),
                facts={"name": name, "request_hash": request_hash, "count": len(answer.refusals)},
                body=Content(errors, "application/json"),
            )
            reply = errors.decode()
        await ctx.record.flush()
        return ToolMessage(content=reply, tool_call_id=call_id, name="submit_output")
