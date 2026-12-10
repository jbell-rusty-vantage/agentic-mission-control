"""Register operations, publish their facts and compare their contracts.

The API process registers entries at startup. The interfaces and development tools consume
the snapshots and compare releases. This module uses edge types, schema shapes, canonical
JSON and the snapshot file format.

Spec: 01, 5.6, 7.3 and 7.4, and appendices A1 and A2.
"""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Iterable, Mapping
from typing import cast

from mission_control.domain.engine.compiler.registry.compiler_registries import CompilerRegistries
from mission_control.domain.surface.edge_catalog import EDGE_WIRE
from mission_control.domain.surface.edge_types import (
    CodeFacts,
    EntryFacts,
    FailureKind,
    Hash,
    JsonValue,
    LocalOperation,
    OperationEntry,
    RegistryError,
    RegistrySnapshot,
)
from mission_control.domain.surface.feature_keys import FEATURE_KEYS
from mission_control.domain.surface.local_operations import LOCAL_OPERATIONS
from mission_control.domain.surface.registry_json import canonical_json, hash_json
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


def _check_shapes(entry: OperationEntry) -> None:
    """A1, step 7: both types are frozen dataclasses of the table; a `bytes` field only as the
    request's document field, and none in the reply."""
    if not is_frozen_dataclass(entry.request) or not is_frozen_dataclass(entry.reply):
        raise RegistryError("bad_shape", entry.name)
    try:
        hints = field_types(entry.request)
        for field in dataclasses.fields(entry.request):
            shape(
                hints[field.name],
                bytes_ok=field.name == entry.document_field,
                seen=(entry.request,),
                fields_bytes_ok=False,
            )
        shape(entry.reply, bytes_ok=False, fields_bytes_ok=False)
    except RegistryError as error:
        raise RegistryError("bad_shape", entry.name) from error


# ---------------------------------------------------------------------------------------------
# A2: the contract hash, the facts, the snapshot
# ---------------------------------------------------------------------------------------------


def contract_hash(entry: OperationEntry) -> Hash:
    """Hash the entry's contract with a client.

    Args:
        entry: The operation whose name, access rules and wire shapes make up the contract.

    Returns:
        The hash of the contract.

    Spec: A2 and R-01-39.
    """
    facts: dict[str, JsonValue] = {
        "name": entry.name,
        "mode": entry.mode,
        "principals": cast(list[JsonValue], sorted(entry.principals)),
        "personOnly": entry.person_only,
        "request": shape(entry.request),
        "reply": shape(entry.reply),
        "document_field": entry.document_field,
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


def _entry_facts(entry: OperationEntry) -> EntryFacts:
    return EntryFacts(
        name=entry.name,
        mode=entry.mode,
        principals=tuple(sorted(entry.principals)),
        person_only=entry.person_only,
        features=tuple(sorted(entry.features)),
        owner=entry.owner,
        request_schema=shape(entry.request),
        reply_schema=shape(entry.reply),
        summary=entry.summary,
        group=entry.group,
        surfaces=tuple(sorted(entry.surfaces)),
        document_field=entry.document_field,
        local=entry.local is not None,
        contract_hash=contract_hash(entry),
    )


# ---------------------------------------------------------------------------------------------
# A2: what changed, and whether a read stays compatible
# ---------------------------------------------------------------------------------------------


def _properties(schema: Mapping[str, JsonValue]) -> Mapping[str, JsonValue]:
    properties = schema.get("properties")
    return properties if isinstance(properties, dict) else {}


def _required(schema: Mapping[str, JsonValue]) -> frozenset[str]:
    required = schema.get("required")
    if not isinstance(required, list):
        return frozenset()
    return frozenset(item for item in required if isinstance(item, str))


def _field_changes(
    side: str, old: Mapping[str, JsonValue], new: Mapping[str, JsonValue]
) -> list[str]:
    old_fields, new_fields = _properties(old), _properties(new)
    old_required, new_required = _required(old), _required(new)
    changes: list[str] = []
    for field in sorted(set(old_fields) | set(new_fields)):
        if field not in old_fields:
            changes.append(f"{side}.{field}: added")
        elif field not in new_fields:
            changes.append(f"{side}.{field}: removed")
        elif canonical_json(old_fields[field]) != canonical_json(new_fields[field]):
            changes.append(f"{side}.{field}: changed")
        elif (field in old_required) != (field in new_required):
            requirement = "now required" if field in new_required else "now optional"
            changes.append(f"{side}.{field}: {requirement}")
    return changes


def changed_since(old: EntryFacts, new: EntryFacts) -> tuple[str, ...]:
    """List changes a client needs to know about for an operation.

    Args:
        old: The operation facts from the earlier release.
        new: The operation facts from the current release.

    Returns:
        A short description of each change.

    Spec: A2.
    """
    changes: list[str] = []
    if old.mode != new.mode:
        changes.append("mode")
    if old.principals != new.principals:
        changes.append("principals")
    if old.person_only != new.person_only:
        changes.append("personOnly")
    changes.extend(_field_changes("request", old.request_schema, new.request_schema))
    changes.extend(_field_changes("reply", old.reply_schema, new.reply_schema))
    if old.document_field != new.document_field:
        changes.append("document_field")
    if not changes and old.contract_hash != new.contract_hash:
        changes.append("contract")
    return tuple(changes)


def reads_compatible(old: RegistrySnapshot, new: RegistrySnapshot) -> tuple[str, ...]:
    """Find the changes that break reads from an earlier release.

    Args:
        old: The snapshot from the earlier release.
        new: The snapshot being checked.

    Returns:
        One description per breaking change.

    Spec: A2 and R-01-43.
    """
    breaks: list[str] = []
    for name in sorted(old.entries):
        before = old.entries[name]
        if before.mode != "read":
            continue
        after = new.entries.get(name)
        if after is None:
            breaks.append(f"{name}: removed")
            continue
        old_fields, new_fields = (
            _properties(before.request_schema),
            _properties(after.request_schema),
        )
        old_required, new_required = (
            _required(before.request_schema),
            _required(after.request_schema),
        )
        for field in sorted(set(old_fields) | set(new_fields)):
            if field not in new_fields:
                breaks.append(f"{name}: request.{field} removed")
            elif field not in old_fields:
                if field in new_required:
                    breaks.append(f"{name}: request.{field} added as required")
            elif field in new_required and field not in old_required:
                breaks.append(f"{name}: request.{field} now required")
        for field in sorted(_properties(before.reply_schema)):
            if field not in _properties(after.reply_schema):
                breaks.append(f"{name}: reply.{field} removed")
    return tuple(breaks)


# ---------------------------------------------------------------------------------------------
# The registry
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
        self._entries: dict[str, OperationEntry] = {}
        self._sealed = False

    def register(self, entry: OperationEntry) -> None:
        """Check an operation against the registry rules and store it.

        Args:
            entry: The operation to register.

        Raises:
            RegistryError: The first rule that the entry fails.

        Spec: A1.
        """
        name = entry.name
        if self._sealed:
            raise RegistryError("sealed", name)
        if len(name) > OPERATION_NAME_LONGEST or not OPERATION_NAME.fullmatch(name):
            raise RegistryError("bad_name", name)
        if name in self._entries:
            raise RegistryError("duplicate_name", name)
        if not entry.principals:
            raise RegistryError("no_principals", name)
        if entry.person_only and entry.principals != frozenset({"person"}):
            raise RegistryError("person_only_kinds", name)
        if not entry.features:
            raise RegistryError("no_features", name)
        if any(key not in self._feature_keys for key in entry.features):
            raise RegistryError("unknown_feature", name)
        summary = entry.summary
        if not summary or len(summary) > _SUMMARY_LONGEST or _holds_line_break(summary):
            raise RegistryError("bad_summary", name)
        _check_shapes(entry)
        request_types = field_types(entry.request)
        request_fields = {field.name for field in dataclasses.fields(entry.request)}
        if entry.document_field is not None and (
            entry.document_field not in request_fields
            or unwrap_new_type(request_types[entry.document_field]) is not bytes
        ):
            raise RegistryError("bad_document_field", name)
        if request_fields & RESERVED_FIELDS:
            raise RegistryError("reserved_field", name)
        if "sdk" in entry.surfaces:
            raise RegistryError("sdk_not_built", name)
        if ("mcp" in entry.surfaces) != (entry.group is not None):
            raise RegistryError("tool_without_group", name)
        if "cli" in entry.surfaces and "api" not in entry.surfaces and entry.local is None:
            raise RegistryError("cli_without_api", name)
        if entry.local is not None and entry.mode == "act":
            raise RegistryError("local_act", name)
        local_operation = self._local_operations.get(name)
        if (entry.local is None) != (local_operation is None) or (
            local_operation is not None
            and (
                local_operation.request is not entry.request
                or local_operation.document_field != entry.document_field
                or local_operation.local is not entry.local
            )
        ):
            raise RegistryError("local_mismatch", name)
        self._entries[name] = entry

    def get(self, name: str) -> OperationEntry | None:
        """Look up a registered operation by name.

        Args:
            name: The published operation name.

        Returns:
            The entry when it exists, or None.
        """
        return self._entries.get(name)

    def entries(self) -> tuple[OperationEntry, ...]:
        """Return every registered entry sorted by name."""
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
        entries = {entry.name: _entry_facts(entry) for entry in self.entries()}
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
