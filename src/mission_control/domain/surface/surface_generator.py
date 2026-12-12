"""The Surface generator (01, 7.4): what each surface needs, made from a registry snapshot.

The API's routes, the MCP server's tools and the `missionctl` commands are made here and written by
no hand (R-01-36). It hides the route shape, how a document's bytes travel, the one envelope, the
mapping of a refusal to a status, an error mark and an exit code, and the filtering of a tool list
by principal kind. It renders nothing that belongs to one operation.

An MCP tool item is built from the published facts alone (`mcp_tools`, `tool_list_items`), so the
binder that sends `tools/list` and `check_ceilings`, which measures each agent tool profile's list,
read the same thing (U18).

`sdk_module` (7.4) is specified so that an entry carries what an SDK needs, and is not built: it is
built at build step 13 with the offer to other people (R-01-37).

Pure: each function is from a snapshot (or a result) to data; none reads the clock, the environment
or a file (invariant 3).
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, cast, get_args
from uuid import UUID

from mission_control.domain.engine.compiler.findings import Remedy, encode_remedy
from mission_control.domain.engine.compiler.manifest_types import JsonPointer
from mission_control.domain.surface.edge_types import (
    DispatchResult,
    Edit,
    EntryFacts,
    FailureKind,
    Hash,
    JsonValue,
    PrincipalKind,
    Refusal,
    RegistrySnapshot,
    ToolGroup,
)
from mission_control.domain.surface.operation_registry import WIRE_OF_KIND
from mission_control.domain.surface.registry_json import canonical_json

_GROUP_ORDER: tuple[ToolGroup, ...] = get_args(ToolGroup)


@dataclass(frozen=True)
class RouteSpec:
    """One for each entry on the API; the OpenAPI document is made from these."""

    path: str  # "/v1/reads/<name>" or "/v1/acts/<name>"; the method is POST
    name: str
    document_field: str | None  # set: the request is multipart, and this is the bytes part's name


@dataclass(frozen=True)
class ToolAnnotations:
    """MCP's hints about what a tool's call does (protocol 2025-06-18), from the entry's mode and
    effect. An act is idempotent per request id, not per arguments, so only a read is marked so."""

    title: str
    read_only: bool  # readOnlyHint
    destructive: bool  # destructiveHint
    idempotent: bool  # idempotentHint
    open_world: bool  # openWorldHint: it reaches a service outside Mission Control, or paid work


@dataclass(frozen=True)
class ToolSpec:
    """One MCP tool as an agent sees it. No output schema (decision 8): the reply's shape costs
    tokens on every list, and the text of a call's result already says what came back."""

    name: str  # the operation's name
    title: str
    description: str  # the entry's description: summary, when to use it, refusals
    input_schema: Mapping[str, JsonValue]  # the request schema with a note on every field; see A4
    annotations: ToolAnnotations
    group: ToolGroup


@dataclass(frozen=True)
class FlagSpec:
    flag: str  # "--" and the field's name with "_" written "-"
    field: str
    form: Literal["value", "switch", "repeat", "json", "secret"]
    required: bool


@dataclass(frozen=True)
class CommandSpec:
    name: str  # the operation's name
    flags: tuple[FlagSpec, ...]  # one for each request field but the document field
    document_field: str | None  # read from a path, or from standard input when the path is `-`
    local: bool
    # The command's words, the name split on `_`: `missionctl <domain> <verb...>` (U16);
    # `catalog_approve_tools` is `missionctl catalog approve tools`.
    words: tuple[str, ...] = ()


@dataclass(frozen=True)
class SkillEntry:
    name: str
    summary: str
    command_line: str  # `missionctl <words>` with its required flags and its document argument


@dataclass(frozen=True)
class WireError:
    status: int  # API
    exit: int  # `missionctl`
    retry_after_seconds: int | None  # set when the first refusal's kind is `passing`


@dataclass(frozen=True)
class CeilingFinding:
    """One agent tool profile's list past a ceiling."""

    profile: str
    code: Literal["too_many_tools", "list_too_long"]
    measured: int
    limit: int


@dataclass(frozen=True)
class ProfileMeasure:
    """The size of one agent tool profile's list: its tools, and its tokens as sent."""

    profile: str
    tools: int
    tokens: int

    def __str__(self) -> str:
        return f"{self.profile} {self.tools} tools, {self.tokens:,} tokens"


TokenCounter = Callable[[str], int]

# A4 and R-01-45: the ceilings of an agent's tool list, checked for each tool profile at each
# version cut. Knowledge Services' K1 (R-K1-16) holds its own tool lists to the same numbers.
MOST_TOOLS = 30
MOST_LIST_TOKENS = 6000
# `request_id`'s property in every tool's input schema: not a field of any request.
_REQUEST_ID_PROPERTY: dict[str, JsonValue] = {
    "type": "string",
    "description": "Optional. Reuse it to repeat a call safely.",
}


_PASSING_WAIT_SECONDS = 2


def _entries_on(s: RegistrySnapshot, surface: str) -> list[EntryFacts]:
    return [s.entries[name] for name in sorted(s.entries) if surface in s.entries[name].surfaces]


def routes(s: RegistrySnapshot) -> tuple[RouteSpec, ...]:
    """A3: one route for each entry on the API, in name order."""
    return tuple(
        RouteSpec(
            path=("/v1/reads/" if facts.mode == "read" else "/v1/acts/") + facts.name,
            name=facts.name,
            document_field=facts.document_field,
        )
        for facts in _entries_on(s, "api")
    )


def _noted(prop: JsonValue, note: str | None) -> JsonValue:
    """A property of the request schema with its field note as its `description`."""
    if note is None or not isinstance(prop, dict):
        return prop
    return {**prop, "description": note}


def _tool_input_schema(facts: EntryFacts) -> dict[str, JsonValue]:
    """The request schema an agent fills in: each field with its note and the limits the schema
    already holds, the document as a string (its text over MCP), and the optional `request_id`."""
    schema = dict(facts.request_schema)
    raw = schema.get("properties")
    given: dict[str, JsonValue] = dict(raw) if isinstance(raw, dict) else {}
    properties = {name: _noted(prop, facts.field_notes.get(name)) for name, prop in given.items()}
    if facts.document_field is not None:
        properties[facts.document_field] = _noted(
            {"type": "string"}, facts.field_notes.get(facts.document_field)
        )
    properties["request_id"] = dict(_REQUEST_ID_PROPERTY)
    schema["properties"] = properties
    return schema


def _annotations(facts: EntryFacts) -> ToolAnnotations:
    read = facts.mode == "read"
    return ToolAnnotations(
        title=facts.title,
        read_only=read,
        destructive=facts.effect == "destructive",
        idempotent=read,
        open_world=facts.effect in ("external", "starts_work"),
    )


def mcp_tools(s: RegistrySnapshot, kind: PrincipalKind) -> tuple[ToolSpec, ...]:
    """A4: the tools a caller of `kind` is shown, by group in the order of `ToolGroup`, then by
    name. A service reaches Mission Control through the API only (R-01-31). The binder narrows
    the list to a scoped caller's grant."""
    if kind == "service":
        return ()
    tools = [
        ToolSpec(
            name=facts.name,
            title=facts.title,
            description=facts.description,
            input_schema=_tool_input_schema(facts),
            annotations=_annotations(facts),
            group=facts.group,
        )
        for facts in _entries_on(s, "mcp")
        if kind in facts.principals and facts.group is not None  # A1 holds: mcp has a group
    ]
    return tuple(sorted(tools, key=lambda tool: (_GROUP_ORDER.index(tool.group), tool.name)))


def profile_tools(s: RegistrySnapshot, profile: str) -> tuple[ToolSpec, ...]:
    """The tool list an agent installed with `profile` is shown: the agent's tools that the
    profile's grant holds, as the binder filters them by that grant.

    Raises:
        KeyError: The snapshot publishes no profile of that name.
    """
    held = frozenset(s.profiles[profile])
    return tuple(tool for tool in mcp_tools(s, "agent") if tool.name in held)


def _flag_form(schema: JsonValue) -> Literal["value", "switch", "repeat", "json", "secret"]:
    if not isinstance(schema, dict) or not schema:
        return "json"
    if schema.get("writeOnly") is True:
        return "secret"
    # A nullable field (`anyOf` of one type and null) takes the flag of its one type: a list that
    # may be null is still a repeated flag (2026-12-10: `find --families` took no value at all).
    variants = schema.get("anyOf")
    if isinstance(variants, list):
        concrete = [v for v in variants if isinstance(v, dict) and v.get("type") != "null"]
        if len(concrete) == 1 and concrete[0].get("type") in ("array", "object", "boolean"):
            return _flag_form(concrete[0])
    kind = schema.get("type")
    if kind == "boolean":
        return "switch"
    if kind == "array":
        return "repeat"
    if kind == "object":
        return "json"
    return "value"


def cli_commands(s: RegistrySnapshot) -> tuple[CommandSpec, ...]:
    """A3: one `missionctl <domain> <verb...>` for each entry with `cli`, in name order: a flag for
    each request field but the document field, which is one positional argument."""
    commands: list[CommandSpec] = []
    for facts in _entries_on(s, "cli"):
        raw = facts.request_schema.get("properties")
        properties = raw if isinstance(raw, dict) else {}
        listed = facts.request_schema.get("required")
        required = set(listed) if isinstance(listed, list) else set()
        flags = tuple(
            FlagSpec(
                # A secret field is read from a file, or from standard input when no file is given.
                flag="--"
                + field.replace("_", "-")
                + ("-file" if _flag_form(schema) == "secret" else ""),
                field=field,
                form=_flag_form(schema),
                required=field in required and _flag_form(schema) != "secret",
            )
            for field, schema in properties.items()
            if field != facts.document_field
        )
        commands.append(
            CommandSpec(
                name=facts.name,
                flags=flags,
                document_field=facts.document_field,
                local=facts.local,
                words=tuple(facts.name.split("_")),
            )
        )
    return tuple(commands)


def _command_line(command: CommandSpec) -> str:
    words = ["missionctl", *command.words]
    for flag in command.flags:
        if flag.required:
            words.append(flag.flag if flag.form == "switch" else f"{flag.flag} <{flag.field}>")
    if command.document_field is not None:
        words.append(f"<{command.document_field}>")
    return " ".join(words)


def skill_entries(s: RegistrySnapshot) -> tuple[SkillEntry, ...]:
    """A3: one skill entry for each entry with `cli`, naming its `missionctl` command line and
    never an MCP tool (R-01-46). When to use an operation is written by hand in the skill."""
    summaries = {name: facts.summary for name, facts in s.entries.items()}
    return tuple(
        SkillEntry(
            name=command.name, summary=summaries[command.name], command_line=_command_line(command)
        )
        for command in cli_commands(s)
    )


def approximate_tokens(text: str) -> int:
    """The stand-in token counter until 11's (build step 3): the UTF-8 byte count divided by four,
    rounded up."""
    return -(-len(text.encode("utf-8")) // 4)


def tool_list_items(tools: tuple[ToolSpec, ...]) -> list[JsonValue]:
    """The items of the MCP server's `tools/list` result, exactly as the binder sends them:
    `name`, `title`, `description`, `inputSchema`, `annotations`, and the tool's group under
    `_meta.group`. No `outputSchema` (decision 8)."""
    return [
        {
            "name": tool.name,
            "title": tool.title,
            "description": tool.description,
            "inputSchema": dict(tool.input_schema),
            "annotations": {
                "title": tool.annotations.title,
                "readOnlyHint": tool.annotations.read_only,
                "destructiveHint": tool.annotations.destructive,
                "idempotentHint": tool.annotations.idempotent,
                "openWorldHint": tool.annotations.open_world,
            },
            "_meta": {"group": tool.group},
        }
        for tool in tools
    ]


def tool_list_json(tools: tuple[ToolSpec, ...]) -> str:
    """The canonical JSON of `tool_list_items`: the text `check_ceilings` counts (A4, "the JSON of
    the whole list as the MCP server sends it")."""
    return canonical_json(tool_list_items(tools)).decode("utf-8")


def profile_measures(s: RegistrySnapshot, count: TokenCounter) -> tuple[ProfileMeasure, ...]:
    """Measure each agent tool profile's list, in the snapshot's order of profiles.

    Args:
        s: The snapshot that publishes the profiles.
        count: The token counter (`approximate_tokens` until 11's).

    Returns:
        For each profile, its tools and the tokens of `tool_list_json` of them.
    """
    return tuple(
        ProfileMeasure(name, len(tools), count(tool_list_json(tools)))
        for name in s.profiles
        for tools in (profile_tools(s, name),)
    )


def check_ceilings(s: RegistrySnapshot, count: TokenCounter) -> tuple[CeilingFinding, ...]:
    """A4: hold each agent tool profile's list to the ceilings (R-01-45); a finding fails the cut.

    An agent installed with no profile and no operations still holds every agent tool: that list
    is not measured here (plan U18, an open point for John).

    Args:
        s: The snapshot that publishes the profiles.
        count: The token counter.

    Returns:
        One finding for each ceiling a profile passes; empty when every profile fits.
    """
    findings: list[CeilingFinding] = []
    for measure in profile_measures(s, count):
        if measure.tools > MOST_TOOLS:
            findings.append(
                CeilingFinding(measure.profile, "too_many_tools", measure.tools, MOST_TOOLS)
            )
        if measure.tokens > MOST_LIST_TOKENS:
            findings.append(
                CeilingFinding(measure.profile, "list_too_long", measure.tokens, MOST_LIST_TOKENS)
            )
    return tuple(findings)


def to_json(value: object) -> JsonValue:
    """A reply as JSON, by the shapes of 7.2: a frozen dataclass is an object of its fields in
    their order, a mapping an object, a tuple a list, a frozenset a list in canonical order, a
    UUID and a date-time strings."""
    if value is None or isinstance(value, bool | int | float | str):
        return value
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Remedy):
        return to_json(encode_remedy(value))
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {
            field.name: to_json(getattr(value, field.name)) for field in dataclasses.fields(value)
        }
    if isinstance(value, Mapping):
        return {str(key): to_json(item) for key, item in value.items()}
    if isinstance(value, frozenset):
        items = [to_json(item) for item in value]
        return sorted(items, key=canonical_json)
    if isinstance(value, list | tuple):
        return [to_json(item) for item in value]
    raise ValueError(f"no JSON for a value of type {type(value).__name__}")


def refusal_json(refusal: Refusal) -> dict[str, JsonValue]:
    """One refusal as it travels (01, 5.5; 03, 5.9)."""
    edit = refusal.remedy.edit
    edit_json: JsonValue = None
    if edit is not None:
        edit_json = {"op": edit.op, "pointer": edit.pointer}
        if edit.op != "remove":
            edit_json["value"] = edit.value
    return {
        "code": refusal.code,
        "reason": refusal.reason,
        "where": refusal.where,
        "what": refusal.what,
        "why": refusal.why,
        "retry_safe": refusal.retry_safe,
        "remedy": {"text": refusal.remedy.text, "edit": edit_json},
        "see": refusal.see,
        "kind": refusal.kind,
        "fingerprint": refusal.fingerprint,
        "detail_ref": refusal.detail_ref,
    }


def refusal_from_json(item: Mapping[str, Any]) -> Refusal:
    """One refusal as it travels, read back: the inverse of `refusal_json` (`missionctl`). A key
    missing or of another type raises KeyError, TypeError or AttributeError."""
    remedy = item.get("remedy") or {}
    edit = remedy.get("edit")
    return Refusal(
        code=str(item["code"]),
        reason=item.get("reason"),
        where=JsonPointer(str(item.get("where", ""))),
        what=str(item["what"]),
        why=str(item["why"]),
        retry_safe=bool(item["retry_safe"]),
        remedy=Remedy(
            text=str(remedy.get("text", "")),
            edit=None if edit is None else Edit(edit["op"], edit["pointer"], edit.get("value")),
        ),
        see=str(item["see"]),
        kind=cast(FailureKind, item["kind"]),
        fingerprint=Hash(str(item["fingerprint"])),
        detail_ref=item.get("detail_ref"),
    )


def _fields(schema: Mapping[str, JsonValue]) -> set[str]:
    properties = schema.get("properties")
    return set(properties) if isinstance(properties, dict) else set()


def check_parity(s: RegistrySnapshot) -> tuple[str, ...]:
    """7.4 invariant 1: the surfaces made from one snapshot agree with its entries. One string,
    `<name>: <what disagrees>`, for each way they do not: an entry on a surface it is missing from,
    or on one it does not name; a tool or a command whose fields are not the request's."""
    routed = {route.name for route in routes(s)}
    commands = {
        command.name: {flag.field for flag in command.flags}
        | ({command.document_field} if command.document_field else set())
        for command in cli_commands(s)
    }
    kinds = get_args(PrincipalKind)
    tools = {kind: {tool.name: tool for tool in mcp_tools(s, kind)} for kind in kinds}
    found: list[str] = []
    for name in sorted(s.entries):
        facts = s.entries[name]
        fields = _fields(facts.request_schema)
        on_api = "api" in facts.surfaces
        if on_api != (name in routed):
            what = "on api and with no route" if on_api else "a route, not on api"
            found.append(f"{name}: {what}")
        shown = [kind for kind, listed in tools.items() if name in listed]
        can_see = [kind for kind in facts.principals if kind != "service"]
        if "mcp" in facts.surfaces and can_see and not shown:
            found.append(f"{name}: on mcp and in no tool list")
        if "mcp" not in facts.surfaces and shown:
            found.append(f"{name}: in a tool list, and not on mcp")
        for kind in shown:
            if _fields(tools[kind][name].input_schema) - {"request_id"} != fields:
                found.append(f"{name}: the tool shown to {kind} has fields not the request's")
        on_cli = "cli" in facts.surfaces
        if on_cli != (name in commands):
            what = "on cli and with no command" if on_cli else "a command, not on cli"
            found.append(f"{name}: {what}")
        elif name in commands and commands[name] != fields:
            found.append(f"{name}: the command's flags are not the request's fields")
    return tuple(found)


def envelope(result: DispatchResult) -> dict[str, JsonValue]:
    """A6: the one envelope every result travels in (5.4): the request id, and the reply or the
    refusals, never both."""
    if result.refusals:
        return {
            "request_id": result.request_id,
            "refusals": [refusal_json(refusal) for refusal in result.refusals],
        }
    return {"request_id": result.request_id, "reply": to_json(result.reply)}


def to_wire(refusals: tuple[Refusal, ...], s: RegistrySnapshot) -> WireError:
    """A6: the API's status, `missionctl`'s exit and the wait for refusals, from the first."""
    first = refusals[0]
    facts = s.codes.get(first.code)
    if facts is not None and first.kind == facts.kind:
        wait = _PASSING_WAIT_SECONDS if first.kind == "passing" else None
        return WireError(status=facts.status, exit=facts.exit, retry_after_seconds=wait)
    status, exit_status = WIRE_OF_KIND[first.kind]
    return WireError(status=status, exit=exit_status, retry_after_seconds=None)
