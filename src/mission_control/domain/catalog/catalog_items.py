"""Catalog file grammar and version ordering (08, 7.1)."""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Literal, get_args

from mission_control.domain.engine.canonical_json import Hash, hash_bytes, write_canonical
from mission_control.domain.engine.compiler.base_schema import REF_PATTERN as REF_PATTERN
from mission_control.domain.engine.compiler.manifest_types import Ref
from mission_control.domain.engine.compiler.yaml_document import ParsedDocument, read_document
from mission_control.domain.json_value import JsonValue
from mission_control.domain.surface.edge_types import PrincipalId

ItemKind = Literal[
    "schema",
    "check",
    "operator",
    "effect",
    "rubric",
    "contract_profile",
    "transfer_profile",
    "provider",
    "model",
    "workflow",
    "skill",
    "mcp_server",
    "hook",
    "plugin",
    "instruction_part",
    "agent_profile",
    "harness_profile",
    "workflow_profile",
    "content_type",
]
NotAuthoredReason = Literal["shipped_only", "published", "mirrored", "not_built"]
ITEM_KINDS: tuple[ItemKind, ...] = get_args(ItemKind)
NOT_AUTHORED: Mapping[ItemKind, NotAuthoredReason] = {
    "provider": "shipped_only",
    "workflow": "published",
    "content_type": "mirrored",
    "plugin": "not_built",
}
CAPABILITY_KINDS = frozenset({"skill", "mcp_server", "plugin"})
MAX_DOCUMENT_BYTES = 1_048_576
MAX_ITEM_FILE_BYTES = 4_194_304
MAX_ITEM_ID = 128
MAX_VERSION = 64
MAX_TOOLS = 256
MAX_TOOL_NAME = 128
MAX_TOOL_DESCRIPTION = 8_192
MAX_REFS = 2_000
SHOWN_TOOLS = 64
KIND_PAGE = 100
VERSION_PATTERN = (
    r"^(0|[1-9][0-9]*|[0-9]+[a-z][0-9a-z]*)(\.(0|[1-9][0-9]*|[0-9a-z]*[a-z][0-9a-z]*))*$"
)
EXACT_REF_PATTERN = r"^[a-z][a-z0-9_]*:[a-z0-9][a-z0-9_-]*@" + VERSION_PATTERN[1:]


@dataclass(frozen=True)
class RefParts:
    kind: str
    item: str
    version: str
    moving: bool


def parse_ref(ref: str) -> RefParts | None:
    if not re.fullmatch(REF_PATTERN, ref):
        return None
    kind, rest = ref.split(":")
    item, version = rest.split("@")
    moving = version == "latest"
    if (
        len(item) > MAX_ITEM_ID
        or len(version) > MAX_VERSION
        or (not moving and not re.fullmatch(VERSION_PATTERN, version))
    ):
        return None
    return RefParts(kind, item, version, moving)


def version_key(version: str) -> str:
    if not re.fullmatch(VERSION_PATTERN, version):
        raise ValueError(version)
    return ".".join(
        f"0{len(part):03}{part}" if part.isdigit() else "1" + part for part in version.split(".")
    )


def newest(versions: Sequence[str]) -> str | None:
    return max(versions, key=version_key, default=None)


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    description: str
    input_schema: Mapping[str, JsonValue]


@dataclass(frozen=True)
class ItemFile:
    ref: Ref
    kind: ItemKind
    item: str
    version: str
    body: Mapping[str, JsonValue]
    runnable: bool
    tool_definitions: tuple[ToolDefinition, ...] | None
    document: bytes
    hash: Hash
    definitions_hash: Hash | None


class ItemRefused(Exception):
    def __init__(
        self, code: str, reason: str, detail: Mapping[str, JsonValue] | None = None
    ) -> None:
        super().__init__(code, reason)
        self.code = code
        self.reason = reason
        self.detail = detail or {}


def with_definitions(file: ItemFile, definitions: Sequence[ToolDefinition]) -> ItemFile:
    from mission_control.domain.agents.remote_definitions import definitions_hash

    return replace(
        file, tool_definitions=tuple(definitions), definitions_hash=definitions_hash(definitions)
    )


def read_tools(value: Sequence[object], *, served: bool = False) -> tuple[ToolDefinition, ...]:
    """Read wire fields; a served name collision is classified by body validation (7.4)."""
    result: list[ToolDefinition] = []
    names: set[str] = set()
    if len(value) > MAX_TOOLS:
        raise ValueError("definitions")
    for entry in value:
        if not isinstance(entry, dict) or set(entry) != {"name", "description", "input_schema"}:
            raise ValueError("definitions")
        name, desc, schema = entry["name"], entry["description"], entry["input_schema"]
        if (
            not isinstance(name, str)
            or not re.fullmatch(r"[A-Za-z0-9_.-]+", name)
            or len(name) > MAX_TOOL_NAME
            or (not served and name in names)
        ):
            raise ValueError("definitions")
        if (
            not isinstance(desc, str)
            or len(desc) > MAX_TOOL_DESCRIPTION
            or not isinstance(schema, dict)
        ):
            raise ValueError("definitions")
        names.add(name)
        result.append(ToolDefinition(name, desc, schema))
    return tuple(result)


def read_item_file(data: bytes, *, path: str | None = None) -> ItemFile:
    def refusal(reason: str) -> ItemRefused:
        return ItemRefused("ITEM_INVALID", reason, {"path": path} if path is not None else {})

    if len(data) > MAX_ITEM_FILE_BYTES:
        raise refusal("too_large")
    try:
        parsed = read_document(data, limit=MAX_ITEM_FILE_BYTES)
    except (RecursionError, ValueError) as error:
        raise refusal("not_yaml") from error
    if not isinstance(parsed, ParsedDocument):
        raise refusal("not_yaml")
    value = parsed.value
    if set(value) - {"ref", "body", "runnable", "tool_definitions", "state", "admitted", "granted"}:
        raise refusal("unknown_key")
    if value.get("state", "active") != "active" or any(
        value.get(k, True) is not True for k in ("admitted", "granted")
    ):
        raise refusal("key_not_allowed")
    ref = value.get("ref")
    if not isinstance(ref, str) or (parts := parse_ref(ref)) is None:
        raise refusal("bad_ref")
    if parts.moving:
        raise refusal("moving_name")
    if parts.kind not in ITEM_KINDS:
        raise refusal("kind_unknown")
    if path is not None and path != ref.replace(":", "/") + ".yaml":
        raise refusal("path")
    body = value.get("body")
    if body is None:
        body = {}
    runnable = value.get("runnable", True)
    tools = value.get("tool_definitions", [])
    if not isinstance(body, dict) or not isinstance(runnable, bool) or not isinstance(tools, list):
        raise refusal("wrong_type")
    definitions = None
    if "tool_definitions" in value:
        if parts.kind != "mcp_server":
            raise refusal("definitions")
        try:
            definitions = read_tools(tools)
        except ValueError as error:
            raise refusal("definitions") from error
    try:
        document = write_canonical({"body": body, "ref": ref})
    except (RecursionError, ValueError) as error:
        raise refusal("not_yaml") from error
    if len(document) > MAX_DOCUMENT_BYTES:
        raise refusal("document_too_large")
    file = ItemFile(
        Ref(ref),
        parts.kind,
        parts.item,
        parts.version,
        body,
        runnable,
        None,
        document,
        hash_bytes(document),
        None,
    )
    if definitions is None:
        return file
    try:
        return with_definitions(file, definitions)
    except (RecursionError, ValueError) as error:
        raise refusal("definitions") from error


def act_refusal(
    act: Literal["retire", "revoke", "approve", "admit"],
    subject: PrincipalId,
    publisher: PrincipalId | None,
    owner: PrincipalId,
) -> str | None:
    """Who may change a version: the tenant owner always; for retire and admit also its publisher
    (the person an agent acted for, when an agent put it). Revoke and approve are the owner's.

    Returns:
        None when the subject may act, else the refusal's reason.
    """
    if subject == owner or (act in ("retire", "admit") and subject == publisher):
        return None
    return "not_publisher" if act in ("retire", "admit") else "not_owner"
