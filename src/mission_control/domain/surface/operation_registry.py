"""Validate operation specs and seal their published facts.

Materialization registers each spec with the owner and MCP group its domain gives it, and seals a
snapshot for the binders and the snapshot tool. The registry uses edge types, schema shapes,
canonical JSON and the snapshot file format.

Spec: 01, 5.6, 7.3 and 7.4, and appendices A1 and A2.
"""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import cast

from mission_control.domain.engine.compiler.registry.compiler_registries import CompilerRegistries
from mission_control.domain.surface.constraints import request_schema_of
from mission_control.domain.surface.edge_catalog import EDGE_WIRE
from mission_control.domain.surface.edge_types import (
    CodeFacts,
    EntryFacts,
    FailureKind,
    Hash,
    JsonValue,
    LocalOperation,
    RegistryError,
    RegistrySnapshot,
    ToolGroup,
)
from mission_control.domain.surface.feature_keys import FEATURE_KEYS
from mission_control.domain.surface.local_operations import LOCAL_OPERATIONS
from mission_control.domain.surface.operation_spec import OperationSpec
from mission_control.domain.surface.registry_json import hash_json
from mission_control.domain.surface.schema_shape import (
    field_types,
    is_frozen_dataclass,
    shape,
    unwrap_new_type,
)
from mission_control.domain.surface.snapshot_file import registry_hash

# A1, step 1: one to four words of `[a-z][a-z0-9]*` joined by `_`, at most 40 characters.
OPERATION_NAME = re.compile(r"[a-z][a-z0-9]*(?:_[a-z][a-z0-9]*){0,3}")
OPERATION_NAME_LONGEST = 40
# A1 sets the limit for the one-line summary shared by all surfaces.
_SUMMARY_LONGEST = 500
# The refusal codes a tool's description names: enough for an agent to expect the usual ones,
# few enough that a code-heavy operation does not spend the tool list's tokens on them.
_REFUSALS_SHOWN = 6
# A1, step 9: the names every `missionctl` command takes as its own flags (01, 7.4).
RESERVED_FIELDS = frozenset({"json", "profile", "server", "request_id"})
# 01, 5.6 and A2: a code's status and exit from its kind, for every code but the edge's ten; and
# for a refusal `repeat_passing` rewrote (A6, `to_wire` step 4).
WIRE_OF_KIND: Mapping[str, tuple[int, int]] = {
    "fixable": (422, 1),
    "needs_person": (403, 3),
    "passing": (503, 4),
}
_VERSION = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")


def version_triple(text: str) -> tuple[int, int, int] | None:
    """Parse a release or contract version for numeric comparison.

    Args:
        text: A version in major.minor.patch form.

    Returns:
        The version's integers, or None for text such as dev.

    Spec: A2 and A8.
    """
    match = _VERSION.fullmatch(text)
    if match is None:
        return None
    major, minor, patch = (int(part) for part in match.groups())
    return (major, minor, patch)


def version_text(version: tuple[int, int, int]) -> str:
    """Write the three version components as dotted decimal text.

    Args:
        version: Major, minor and patch components.

    Returns:
        The formatted version.
    """
    return ".".join(str(part) for part in version)


@dataclass(frozen=True)
class Published:
    """A registered spec with the two facts its domain gives it: the owner (the domain's title)
    and the MCP group (the domain's name, or None when the operation is no tool)."""

    spec: OperationSpec
    owner: str
    group: ToolGroup | None


def _check_shapes(spec: OperationSpec) -> None:
    """A1, step 7: both types are frozen dataclasses of the table; a `bytes` field only as the
    request's document field, and none in the reply."""
    if not is_frozen_dataclass(spec.request) or not is_frozen_dataclass(spec.reply):
        raise RegistryError("bad_shape", spec.name)
    try:
        hints = field_types(spec.request)
        for field in dataclasses.fields(spec.request):
            shape(
                hints[field.name],
                bytes_ok=field.name == spec.document_field,
                seen=(spec.request,),
                fields_bytes_ok=False,
            )
        shape(spec.reply, bytes_ok=False, fields_bytes_ok=False)
    except RegistryError as error:
        raise RegistryError("bad_shape", spec.name) from error


# ---------------------------------------------------------------------------------------------
# A2: the contract hash, the facts, the snapshot
# ---------------------------------------------------------------------------------------------


def contract_hash(spec: OperationSpec) -> Hash:
    """Hash the operation's contract with a client.

    Args:
        spec: The operation whose name, access rules and wire shapes make up the contract.

    Returns:
        The hash of the contract.

    Spec: A2 and R-01-39.
    """
    facts: dict[str, JsonValue] = {
        "name": spec.name,
        "mode": spec.mode,
        "principals": cast(list[JsonValue], sorted(spec.callers)),
        "personOnly": spec.person_only,
        "request": _request_schema(spec),
        "reply": shape(spec.reply),
        "document_field": spec.document_field,
    }
    return hash_json(facts)


def code_facts(
    code: str,
    owner: str,
    kind: FailureKind,
    retry_safe: bool,
    meaning: str,
    remedy: str,
    status: int | None = None,
    exit: int | None = None,  # noqa: A002 (the field's name in 01, 7.2)
) -> CodeFacts:
    """Build the published facts for one refusal code.

    Args:
        code: The refusal code.
        owner: The part of the system that owns the code.
        kind: The kind of failure, which sets the default status and exit.
        retry_safe: Whether repeating the call is safe.
        meaning: The reason the refusal occurs.
        remedy: What the caller can do about it.
        status: An explicit HTTP status for an edge code.
        exit: An explicit command exit status for an edge code.

    Returns:
        The refusal code's published facts.

    Spec: A2.
    """
    default_status, default_exit = WIRE_OF_KIND[kind]
    return CodeFacts(
        code=code,
        owner=owner,
        kind=kind,
        retry_safe=retry_safe,
        status=default_status if status is None else status,
        exit=default_exit if exit is None else exit,
        meaning=meaning,
        remedy=remedy,
    )


def _request_schema(spec: OperationSpec) -> dict[str, JsonValue]:
    """The request schema the operation publishes, with its limits written in."""
    return request_schema_of(spec.request, spec.constraints)


def tool_description(spec: OperationSpec) -> str:
    """Write what an agent reads before choosing the operation's tool, as one paragraph.

    The summary; when to pick it (`use_when`); whether the work is finished when the call
    returns; that a reply carries the manifest's problems, when it does; and how the call can be
    refused, the operation's own codes, at most six of them.

    Args:
        spec: The operation.

    Returns:
        The tool's description, published with the entry.

    Spec: plan SPEC §12; PROPOSAL decision 8.
    """
    text = spec.summary
    if spec.use_when:
        text += f" Use when: {spec.use_when}"
    if spec.completion.when == "later":
        text += f" Not finished on return: follow with {', '.join(spec.completion.follow)}."
    if spec.reply_holds_findings:
        text += " The manifest's problems come back in the reply, each with its line."
    if spec.refuses or spec.refuses_compile:
        shown = ", ".join(spec.refuses[:_REFUSALS_SHOWN])
        left = len(spec.refuses) - _REFUSALS_SHOWN
        more = f" and {left} more" if left > 0 else ""
        family = " or any compile finding" if spec.refuses_compile else ""
        text += f" Refusals: {shown}{more}{family}."
    return text


def _entry_facts(published: Published) -> EntryFacts:
    spec = published.spec
    return EntryFacts(
        title=spec.title,
        description=tool_description(spec),
        effect=spec.effect,
        field_notes=dict(spec.field_notes),
        name=spec.name,
        mode=spec.mode,
        principals=tuple(sorted(spec.callers)),
        person_only=spec.person_only,
        features=tuple(sorted(spec.features)),
        owner=published.owner,
        request_schema=_request_schema(spec),
        reply_schema=shape(spec.reply),
        summary=spec.summary,
        group=published.group,
        surfaces=tuple(sorted(spec.surfaces)),
        document_field=spec.document_field,
        local=spec.local is not None,
        contract_hash=contract_hash(spec),
    )


# ---------------------------------------------------------------------------------------------
# Register and seal operation entries
# ---------------------------------------------------------------------------------------------


def _holds_line_break(text: str) -> bool:
    return text.splitlines() != [text]


class OperationRegistry:
    """The operations registered by a process at startup.

    Taking a snapshot seals the registry. The constructor accepts feature keys and local
    operations so tests can supply the values for each case.

    Used by: API startup and the development snapshot builder.
    Spec: 01, 7.3.
    """

    def __init__(
        self,
        feature_keys: Iterable[str] = FEATURE_KEYS,
        local_operations: Mapping[str, LocalOperation] = LOCAL_OPERATIONS,
    ) -> None:
        self._feature_keys = frozenset(feature_keys)
        self._local_operations = local_operations
        self._entries: dict[str, Published] = {}
        self._sealed = False

    def register(self, spec: OperationSpec, *, owner: str, group: ToolGroup | None) -> None:
        """Check an operation against the registry rules and store it.

        Args:
            spec: The operation to register, under its name.
            owner: The published owner, the title of the operation's domain.
            group: The MCP tool group, the domain's name; None when the operation is no tool.

        Raises:
            RegistryError: The first rule that the operation fails.

        Spec: A1.
        """
        name = spec.name
        if self._sealed:
            raise RegistryError("sealed", name)
        if len(name) > OPERATION_NAME_LONGEST or not OPERATION_NAME.fullmatch(name):
            raise RegistryError("bad_name", name)
        if name in self._entries:
            raise RegistryError("duplicate_name", name)
        if not spec.callers:
            raise RegistryError("no_principals", name)
        if spec.person_only and spec.callers != frozenset({"person"}):
            raise RegistryError("person_only_kinds", name)
        if not spec.features:
            raise RegistryError("no_features", name)
        if any(key not in self._feature_keys for key in spec.features):
            raise RegistryError("unknown_feature", name)
        summary = spec.summary
        if not summary or len(summary) > _SUMMARY_LONGEST or _holds_line_break(summary):
            raise RegistryError("bad_summary", name)
        _check_shapes(spec)
        request_types = field_types(spec.request)
        request_fields = {field.name for field in dataclasses.fields(spec.request)}
        if spec.document_field is not None and (
            spec.document_field not in request_fields
            or unwrap_new_type(request_types[spec.document_field]) is not bytes
        ):
            raise RegistryError("bad_document_field", name)
        if request_fields & RESERVED_FIELDS:
            raise RegistryError("reserved_field", name)
        if "sdk" in spec.surfaces:
            raise RegistryError("sdk_not_built", name)
        if ("mcp" in spec.surfaces) != (group is not None):
            raise RegistryError("tool_without_group", name)
        if "cli" in spec.surfaces and "api" not in spec.surfaces and spec.local is None:
            raise RegistryError("cli_without_api", name)
        if spec.local is not None and spec.mode == "act":
            raise RegistryError("local_act", name)
        local_operation = self._local_operations.get(name)
        if (spec.local is None) != (local_operation is None) or (
            local_operation is not None
            and (
                local_operation.request is not spec.request
                or local_operation.document_field != spec.document_field
                or local_operation.local is not spec.local
            )
        ):
            raise RegistryError("local_mismatch", name)
        self._entries[name] = Published(spec, owner, group)

    def get(self, name: str) -> OperationSpec | None:
        """Look up a registered operation by name.

        Args:
            name: The published operation name.

        Returns:
            The spec when it exists, or None.
        """
        published = self._entries.get(name)
        return None if published is None else published.spec

    def entries(self) -> tuple[Published, ...]:
        """Return every registered operation, sorted by name."""
        return tuple(self._entries[name] for name in sorted(self._entries))

    def snapshot(self, release: str, codes: Iterable[CodeFacts]) -> RegistrySnapshot:
        """Seal the registry and capture its published facts.

        Args:
            release: The release publishing this registry.
            codes: The refusal codes published with the entries.

        Returns:
            A snapshot with the entries, codes and their hash.

        Raises:
            RegistryError: A refusal code was given twice.

        Spec: A2.
        """
        self._sealed = True
        entries = {published.spec.name: _entry_facts(published) for published in self.entries()}
        by_code: dict[str, CodeFacts] = {}
        for facts in codes:
            if facts.code in by_code:
                raise RegistryError("duplicate_code", facts.code)
            by_code[facts.code] = facts
        ordered = {code: by_code[code] for code in sorted(by_code)}
        return RegistrySnapshot(
            release=release,
            entries=entries,
            codes=ordered,
            registry_hash=registry_hash(entries, ordered),
        )


def compiler_code_facts(registries: CompilerRegistries) -> tuple[CodeFacts, ...]:
    """Only refusals have transport status. The edge keeps its ten specific status codes."""
    return tuple(
        code_facts(
            entry.code,
            entry.owner,
            entry.kind,
            entry.retry_safe,
            entry.meaning,
            entry.what_to_change,
            *EDGE_WIRE.get(entry.code, (None, None)),
        )
        for entry in registries.codes()
        if entry.kind is not None and entry.retry_safe is not None
    )
