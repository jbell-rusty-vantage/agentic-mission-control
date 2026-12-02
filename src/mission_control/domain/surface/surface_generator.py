"""The Surface generator (01, 7.4): what each surface needs, made from a registry snapshot.

The API's routes, the MCP server's tools and the `missionctl` commands are made here and written by
no hand (R-01-36). It hides the route shape, how a document's bytes travel, the one envelope, the
mapping of a refusal to a status, an error mark and an exit code, and the filtering of a tool list
by principal kind. It renders nothing that belongs to one operation.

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
from typing import Literal, get_args
from uuid import UUID

from mission_control.domain.engine.compiler.findings import Remedy, encode_remedy
from mission_control.domain.surface.edge_types import (
    DispatchResult,
    EntryFacts,
    JsonValue,
    PrincipalKind,
    Refusal,
    RegistrySnapshot,
    ToolGroup,
)
from mission_control.domain.surface.operation_registry import WIRE_OF_KIND, canonical_json

_GROUP_ORDER: tuple[ToolGroup, ...] = get_args(ToolGroup)


@dataclass(frozen=True)
class RouteSpec:
    """One for each entry on the API; the OpenAPI document is made from these."""

    path: str  # "/v1/reads/<name>" or "/v1/acts/<name>"; the method is POST
    name: str
    document_field: str | None  # set: the request is multipart, and this is the bytes part's name


@dataclass(frozen=True)
class ToolSpec:
    name: str  # the operation's name
    description: str  # the entry's summary
    input_schema: Mapping[str, JsonValue]  # the request schema; see A4
    group: ToolGroup


@dataclass(frozen=True)
class FlagSpec:
    flag: str  # "--" and the field's name with "_" written "-"
    field: str
    form: Literal["value", "switch", "repeat", "json"]
    required: bool


@dataclass(frozen=True)
class CommandSpec:
    name: str  # the operation's name: `missionctl <name>`
    flags: tuple[FlagSpec, ...]  # one for each request field but the document field
    document_field: str | None  # read from a path, or from standard input when the path is `-`
    local: bool


@dataclass(frozen=True)
class SkillEntry:
    name: str
    summary: str
    command_line: str  # `missionctl <name>` with its required flags and its document argument


@dataclass(frozen=True)
class WireError:
    status: int  # API
    exit: int  # `missionctl`
    retry_after_seconds: int | None  # set when the first refusal's kind is `passing`


@dataclass(frozen=True)
class CeilingFinding:
    code: Literal["too_many_tools", "list_too_long", "group_too_long"]
    measured: int
    limit: int


TokenCounter = Callable[[str], int]

# A4 and R-01-45: the ceilings of the tool list for the kind `agent`, checked at each version cut.
MOST_TOOLS = 30
MOST_LIST_TOKENS = 6000
MOST_FIND_AND_AUTHOR_TOKENS = 2500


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


def _tool_input_schema(facts: EntryFacts) -> dict[str, JsonValue]:
    schema = dict(facts.request_schema)
    raw = schema.get("properties")
    properties: dict[str, JsonValue] = dict(raw) if isinstance(raw, dict) else {}
    if facts.document_field is not None:
        properties[facts.document_field] = {"type": "string"}
    properties["request_id"] = {"type": "string"}
    schema["properties"] = properties
    return schema


def mcp_tools(s: RegistrySnapshot, kind: PrincipalKind) -> tuple[ToolSpec, ...]:
    """A4: the tools a caller of `kind` is shown, by group in the order of `ToolGroup`, then by
    name. A service reaches Mission Control through the API only (R-01-31)."""
    if kind == "service":
        return ()
    tools = [
        ToolSpec(
            name=facts.name,
            description=facts.summary,
            input_schema=_tool_input_schema(facts),
            group=facts.group,
        )
        for facts in _entries_on(s, "mcp")
        if kind in facts.principals and facts.group is not None  # A1 holds: mcp has a group
    ]
    return tuple(sorted(tools, key=lambda tool: (_GROUP_ORDER.index(tool.group), tool.name)))


def _flag_form(schema: JsonValue) -> Literal["value", "switch", "repeat", "json"]:
    if not isinstance(schema, dict) or not schema:
        return "json"
    kind = schema.get("type")
    if kind == "boolean":
        return "switch"
    if kind == "array":
        return "repeat"
    if kind == "object":
        return "json"
    return "value"


def cli_commands(s: RegistrySnapshot) -> tuple[CommandSpec, ...]:
    """A3: one `missionctl <name>` for each entry with `cli`, in name order: a flag for each
    request field but the document field, which is one positional argument."""
    commands: list[CommandSpec] = []
    for facts in _entries_on(s, "cli"):
        raw = facts.request_schema.get("properties")
        properties = raw if isinstance(raw, dict) else {}
        listed = facts.request_schema.get("required")
        required = set(listed) if isinstance(listed, list) else set()
        flags = tuple(
            FlagSpec(
                flag="--" + field.replace("_", "-"),
                field=field,
                form=_flag_form(schema),
                required=field in required,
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
            )
        )
    return tuple(commands)


def _command_line(command: CommandSpec) -> str:
    words = ["missionctl", command.name]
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
    `name`, `description`, `inputSchema`, and the tool's group under `_meta.group`."""
    return [
        {
            "name": tool.name,
            "description": tool.description,
            "inputSchema": dict(tool.input_schema),
            "_meta": {"group": tool.group},
        }
        for tool in tools
    ]


def tool_list_json(tools: tuple[ToolSpec, ...]) -> str:
    """The canonical JSON of `tool_list_items`: the text `check_ceilings` counts (A4, "the JSON of
    the whole list as the MCP server sends it")."""
    return canonical_json(tool_list_items(tools)).decode("utf-8")


def check_ceilings(s: RegistrySnapshot, count: TokenCounter) -> tuple[CeilingFinding, ...]:
    """A4: the ceilings of the tool list for the kind `agent` (R-01-45); a finding fails the cut."""
    tools = mcp_tools(s, "agent")
    findings: list[CeilingFinding] = []
    if len(tools) > MOST_TOOLS:
        findings.append(CeilingFinding("too_many_tools", len(tools), MOST_TOOLS))
    whole = count(tool_list_json(tools))
    if whole > MOST_LIST_TOKENS:
        findings.append(CeilingFinding("list_too_long", whole, MOST_LIST_TOKENS))
    finding = tuple(tool for tool in tools if tool.group == "find_and_author")
    group = count(tool_list_json(finding))
    if group > MOST_FIND_AND_AUTHOR_TOKENS:
        findings.append(CeilingFinding("group_too_long", group, MOST_FIND_AND_AUTHOR_TOKENS))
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
