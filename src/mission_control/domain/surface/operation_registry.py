"""The Operation registry (01, 7.3): every operation of Mission Control, held once.

Every surface, every client and every page that names an operation is made from it (R-01-36). It
hides the rules an entry must pass (A1), the contract hash, the published form (5.6) and the test
that a read stays compatible (A2). A specification that owns an operation writes one
`OperationEntry` and nothing about routes, tools, commands or statuses.

Pure: no connection, no clock, nothing imported from outside the domain layer. The registry is code,
filled when a process starts; `snapshot` seals it (invariant 3).
"""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Iterable, Mapping
from typing import cast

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
    shape_annotation,
    unwrap_new_type,
)
from mission_control.domain.surface.snapshot_file import registry_hash

# A1, step 1: one to four words of `[a-z][a-z0-9]*` joined by `_`, at most 40 characters.
_NAME = re.compile(r"[a-z][a-z0-9]*(?:_[a-z][a-z0-9]*){0,3}")
_NAME_LONGEST = 40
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
    """A release or a contract version as the triple of integers it is ordered by (A2, A8):
    `0.10.0` is `(0, 10, 0)`, after `(0, 9, 0)`. None for text of another form, such as `dev`.
    The one reader of a version."""
    match = _VERSION.fullmatch(text)
    if match is None:
        return None
    major, minor, patch = (int(part) for part in match.groups())
    return (major, minor, patch)


def version_text(version: tuple[int, int, int]) -> str:
    """A triple of integers written as a version: `(1, 0, 0)` is `1.0.0`. The one writer."""
    return ".".join(str(part) for part in version)


def _check_shapes(entry: OperationEntry) -> None:
    """A1, step 7: both types are frozen dataclasses of the table; a `bytes` field only as the
    request's document field, and none in the reply."""
    if not is_frozen_dataclass(entry.request) or not is_frozen_dataclass(entry.reply):
        raise RegistryError("bad_shape", entry.name)
    try:
        hints = field_types(entry.request)
        for field in dataclasses.fields(entry.request):
            shape_annotation(
                hints[field.name], field.name == entry.document_field, (entry.request,)
            )
        shape_annotation(entry.reply, False, ())
    except RegistryError as error:
        raise RegistryError("bad_shape", entry.name) from error


# ---------------------------------------------------------------------------------------------
# A2: the contract hash, the facts, the snapshot
# ---------------------------------------------------------------------------------------------


def contract_hash(entry: OperationEntry) -> Hash:
    """A2: the hash of what a client must send or may receive. The summary, the group, the
    features, the surfaces and `local` are not in it (R-01-39)."""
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
    """A2: one code's facts. Status and exit default from the kind: `fixable` 422 and 1,
    `needs_person` 403 and 3, `passing` 503 and 4; only the edge's ten pass their own."""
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
            now = "now required" if field in new_required else "now optional"
            changes.append(f"{side}.{field}: {now}")
    return changes


def changed_since(old: EntryFacts, new: EntryFacts) -> tuple[str, ...]:
    """A2: what a client must be told of an operation that changed, each one short string."""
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
    """A2: one string for each way `new` breaks a read of `old` (R-01-43); any string fails the
    cut."""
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
    """Every operation, registered once when a process starts (7.3). `snapshot` seals it.

    `feature_keys` and `local_operations` are the generated card keys and `LOCAL_OPERATIONS`; a
    table of cases gives its own."""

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
        """A1: hold the entry to its rules, in order, and store it; raises RegistryError with the
        reason of the first rule it breaks."""
        name = entry.name
        if self._sealed:
            raise RegistryError("sealed", name)
        if len(name) > _NAME_LONGEST or not _NAME.fullmatch(name):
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
        line = self._local_operations.get(name)
        if (entry.local is None) != (line is None) or (
            line is not None
            and (
                line.request is not entry.request
                or line.document_field != entry.document_field
                or line.local is not entry.local
            )
        ):
            raise RegistryError("local_mismatch", name)
        self._entries[name] = entry

    def get(self, name: str) -> OperationEntry | None:
        return self._entries.get(name)

    def entries(self) -> tuple[OperationEntry, ...]:
        """Every entry, sorted by name."""
        return tuple(self._entries[name] for name in sorted(self._entries))

    def snapshot(self, release: str, codes: Iterable[CodeFacts]) -> RegistrySnapshot:
        """A2: the entries' facts and the codes' facts, and the hash over both. Seals the
        registry; a code given twice raises RegistryError("duplicate_code")."""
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
