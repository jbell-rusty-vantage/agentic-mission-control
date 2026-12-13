"""Build discoverable JSON inputs from the installed SDK, restricted to operator calls."""

from __future__ import annotations

import inspect
import types
from functools import cache
from typing import Any, Union, get_args, get_origin, get_type_hints

import openai
from jsonschema import Draft202012Validator
from jsonschema.protocols import Validator
from pydantic import BaseModel, ConfigDict, create_model

from . import Payload, decisions, responses

# Explicit families prevent access to admin, credentials, Agents and raw HTTP clients.
RESOURCES = {
    "models": "list retrieve",
    "responses": "create retrieve cancel delete compact",
    "responses.input_items": "list",
    "responses.input_tokens": "count",
    "beta.responses": "create retrieve cancel delete compact",
    "beta.responses.input_items": "list",
    "beta.responses.input_tokens": "count",
    "decisions": "create",
    "batches": "create retrieve list cancel",
    "files": "create retrieve list content delete",
    "containers": "create retrieve list delete",
    "containers.files": "create retrieve list delete",
    "containers.files.content": "retrieve",
    "skills": "create retrieve list update delete",
    "skills.versions": "create retrieve list delete",
    "skills.versions.content": "retrieve",
    "conversations": "create retrieve update delete",
    "conversations.items": "list create retrieve delete",
    "vector_stores": "create list retrieve search update delete",
    "vector_stores.files": "create list retrieve update content delete",
    "vector_stores.file_batches": "create retrieve list_files cancel",
    "chat.completions": "create list retrieve update delete",
    "completions": "create",
    "embeddings": "create",
    "moderations": "create",
    "images": "generate edit create_variation",
    "audio.speech": "create",
    "audio.transcriptions": "create",
    "audio.translations": "create",
}
CALLS = {f"{path}.{verb}" for path, verbs in RESOURCES.items() for verb in verbs.split()}
BATCH_ENDPOINTS = {
    "/v1/responses": "responses.create",
    "/v1/chat/completions": "chat.completions.create",
    "/v1/completions": "completions.create",
    "/v1/embeddings": "embeddings.create",
    "/v1/moderations": "moderations.create",
    "/v1/images/generations": "images.generate",
    "/v1/images/edits": "images.edit",
}
# Transport overrides could replace the validated body or redirect a credential.
TRANSPORT = {"timeout", "extra_headers", "extra_body", "extra_query"}


class Refused(ValueError):
    """Safe explanation for the operator, without request values or provider errors."""


class Upload(BaseModel):
    """A named binary input supplied as base64, never an implicit host path."""

    model_config = ConfigDict(extra="forbid")
    filename: str
    base64: str


def method(client: openai.OpenAI, call: str) -> Any:
    """Look up only named, supported calls."""
    if call not in CALLS:
        raise Refused("Unknown call. Use discover to list supported methods.")
    target = client
    for part in call.split("."):
        target = getattr(target, part)
    return target


def _argument_type(hint: Any, name: str) -> Any:
    if get_origin(hint) in (types.UnionType, Union):
        hint = Union[tuple(item for item in get_args(hint) if item is not openai.Omit)]
    if "typing.IO[" in str(hint):
        return Upload | list[Upload] if name in {"files", "image"} else Upload
    return hint


@cache
def schema(call: str) -> Payload:
    """Expose all SDK fields, nested tool unions, literals and required arguments."""
    if call == "batches.submit":
        return _submission_schema()
    if call == "batches.results":
        return {
            **schema("files.content"),
            "description": "Read an output or error JSONL file indexed by custom_id.",
        }
    with openai.OpenAI(api_key="offline") as client:
        function = method(client, call)
        hints = get_type_hints(function)
        fields: dict[str, Any] = {
            name: (
                _argument_type(hints[name], name),
                ... if param.default is inspect.Parameter.empty else None,
            )
            for name, param in inspect.signature(function).parameters.items()
            if name not in TRANSPORT
        }
        model = create_model("Arguments", **fields)
        result: Payload = model.model_json_schema()
        result["description"] = (inspect.getdoc(function) or "").split("Args:")[0].strip()
    for node in [result, *result.get("$defs", {}).values()]:
        if "properties" in node:
            node["additionalProperties"] = False
            for prop in node["properties"].values():
                prop.pop("default", None)
    if call == "batches.create":
        result["properties"]["endpoint"]["enum"] = list(BATCH_ENDPOINTS)
    if call == "decisions.create":
        decisions.describe(result)
    return result


def _submission_schema() -> Payload:
    from copy import deepcopy

    result = deepcopy(schema("batches.create"))
    del result["properties"]["input_file_id"]
    result["properties"]["requests"] = {
        "type": "array",
        "minItems": 1,
        "maxItems": 50000,
        "items": {
            "type": "object",
            "required": ["custom_id", "body"],
            "additionalProperties": False,
            "properties": {
                "custom_id": {"type": "string", "minLength": 1},
                "body": {"type": "object", "description": "Use the endpoint's SDK arguments."},
                "method": {"const": "POST"},
                "url": {"enum": list(BATCH_ENDPOINTS)},
            },
        },
    }
    result["required"] = ["endpoint", "requests"]
    result["description"] = "Validate and upload JSONL then create a 24h batch."
    return result


@cache
def validator(call: str) -> Validator:
    """Compile once for reuse across batch rows."""
    return Draft202012Validator(schema(call))


def validate(call: str, args: Payload) -> None:
    """Refuse malformed inputs without reflecting user data from validation errors."""
    for error in validator(call).iter_errors(args):
        path = ".".join(map(str, error.path)) or "arguments"
        raise Refused(f"{call} invalid {path} ({error.validator}). See discover {call}.")
    if call == "decisions.create":
        if reason := decisions.check_questions(args["questions"]):
            raise Refused(reason)
    if call in {"responses.create", "beta.responses.create"}:
        if reason := responses.check_settings(args):
            raise Refused(reason)
    if call in {"skills.create", "skills.versions.create"} and not args.get("files"):
        raise Refused("Provide skill files or a ZIP upload.")


def _slice(shape: Payload, field: str) -> Payload:
    """Return a usable schema for one field or tool with just its reachable definitions."""
    name, _, tool = field.partition(".")
    if name not in shape["properties"] or (tool and name != "tools"):
        raise Refused("Unknown field. Inspect this call without --field.")
    node = shape["properties"][name]
    definitions = shape.get("$defs", {})
    if tool:
        node = responses.tools(shape).get(tool)
        if node is None:
            raise Refused("Tool unavailable for this call.")
    selected: Payload = {}

    def visit(item: Any) -> None:
        if isinstance(item, list):
            for value in item:
                visit(value)
        if isinstance(item, dict):
            if "$ref" in item:
                key = item["$ref"].split("/")[-1]
                if key not in selected:
                    selected[key] = definitions[key]
                    visit(selected[key])
            for value in item.values():
                visit(value)

    visit(node)
    return {**node, "$defs": selected}


def discover(call: str | None = None, field: str | None = None) -> Payload:
    """Separate SDK capabilities from the project's live model inventory."""
    if call:
        if call == "turn":
            from .session import Turn

            shape = Turn.model_json_schema()
        elif call == "batch.images.edit":
            from .batch import image_edit_schema

            shape = image_edit_schema()
        else:
            shape = schema(call)
        return {
            "sdk": openai.__version__,
            "call": call,
            "schema": _slice(shape, field) if field else shape,
        }
    if field:
        raise Refused("Choose a call for --field.")
    return {
        "sdk": openai.__version__,
        "calls": sorted(CALLS | {"batches.submit", "batches.results"}),
        "discovery": [
            "discover turn",
            "discover responses.create --field tools.shell",
            "discover decisions.create --field questions",
            "discover batch.images.edit",
        ],
        "batch_endpoints": BATCH_ENDPOINTS,
        "models": "Send models.list for this key. Feature availability depends on model and project.",
        "responses": {
            "tools": sorted(responses.tools(schema("responses.create"))),
            "inputs": "input text or ordered messages, media, file IDs, tool calls and outputs",
            "continue": "previous_response_id or conversation. Resend instructions and tools.",
            "cache": ["prompt_cache_key", "prompt_cache_retention", "prompt_cache_options"],
            "structured_output": "text.format with type json_schema",
            "subagents": {
                "call": "beta.responses.create",
                "betas": [responses.MULTI_AGENT],
                "multi_agent": {"enabled": True, "max_concurrent_subagents": 2},
            },
            "sandbox": "containers.create then shell with container_reference, or container_auto",
            "installs": "Request installation via hosted shell with explicit network_policy.",
            "skills": "skills.create then skill_reference with skill_id and version",
            "callbacks": "Return computer_call_output, function_call_output or mcp_approval_response explicitly.",
        },
        "decisions": "gpt-6-luna, 1–400 predicate, choice or score questions. No tool execution.",
        "batch": "batches.submit builds JSONL. batches.create accepts an existing input_file_id.",
        "example": {
            "session": "demo",
            "goal": "Answer briefly",
            "step": "first",
            "call": "responses.create",
            "args": {
                "model": "gpt-6-luna",
                "instructions": {"$goal": True},
                "input": {"$var": "question"},
            },
            "variables": {"question": "What is UTC?"},
        },
    }
