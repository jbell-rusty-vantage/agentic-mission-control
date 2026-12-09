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
import hashlib
import re
import types
import typing
from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any, Literal, cast, get_args, get_origin
from uuid import UUID

from mission_control.domain.surface.edge_types import (
    CodeFacts,
    EntryFacts,
    FailureKind,
    Hash,
    JsonValue,
    LocalOperation,
    OperationEntry,
    OperationMode,
    PrincipalKind,
    RegistrySnapshot,
    SecretText,
    Surface,
    ToolGroup,
)
from mission_control.domain.surface.feature_keys import FEATURE_KEYS
from mission_control.domain.surface.local_operations import LOCAL_OPERATIONS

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


class RegistryError(Exception):
    """A1's and A2's refusal of an entry or a snapshot: `reason` is one of their reasons in code
    ticks, and `name` the entry's name where one is known."""

    def __init__(self, reason: str, name: str | None = None) -> None:
        super().__init__(reason if name is None else f"{reason}: {name}")
        self.reason = reason
        self.name = name


# ---------------------------------------------------------------------------------------------
# RFC 8785 canonical JSON, and the hash over it
# ---------------------------------------------------------------------------------------------


def _number_text(value: float) -> str:
    """A number as ECMAScript writes it (RFC 8785, 3.2.2.3): the shortest digits that read back."""
    if value != value or value in (float("inf"), float("-inf")):
        raise ValueError("canonical JSON has no NaN or infinity")
    if value == 0:
        return "0"
    sign = "-" if value < 0 else ""
    mantissa, _, exponent = repr(abs(value)).partition("e")
    whole, _, fraction = mantissa.partition(".")
    digits = whole + fraction
    point = len(whole) + (int(exponent) if exponent else 0)
    leading = len(digits) - len(digits.lstrip("0"))
    digits, point = digits[leading:].rstrip("0"), point - leading
    count = len(digits)
    if count <= point <= 21:
        text = digits + "0" * (point - count)
    elif 0 < point <= 21:
        text = digits[:point] + "." + digits[point:]
    elif -6 < point <= 0:
        text = "0." + "0" * -point + digits
    else:
        power = point - 1
        text = digits[0] + ("." + digits[1:] if count > 1 else "")
        text += "e" + ("+" if power >= 0 else "-") + str(abs(power))
    return sign + text


def _string_text(value: str) -> str:
    out = ['"']
    for char in value:
        if char == '"':
            out.append('\\"')
        elif char == "\\":
            out.append("\\\\")
        elif char == "\b":
            out.append("\\b")
        elif char == "\f":
            out.append("\\f")
        elif char == "\n":
            out.append("\\n")
        elif char == "\r":
            out.append("\\r")
        elif char == "\t":
            out.append("\\t")
        elif ord(char) < 0x20:
            out.append(f"\\u{ord(char):04x}")
        else:
            out.append(char)
    out.append('"')
    return "".join(out)


def _canonical_text(value: object) -> str:
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() and abs(value) < 1e21 else _number_text(value)
    if isinstance(value, str):
        return _string_text(value)
    if isinstance(value, list | tuple):
        return "[" + ",".join(_canonical_text(item) for item in value) + "]"
    if isinstance(value, Mapping):
        keys = list(value)
        if any(not isinstance(key, str) for key in keys):
            raise ValueError("canonical JSON keys are strings")
        ordered = sorted(keys, key=lambda key: key.encode("utf-16-be"))
        members = (_string_text(key) + ":" + _canonical_text(value[key]) for key in ordered)
        return "{" + ",".join(members) + "}"
    raise ValueError(f"canonical JSON has no value of type {type(value).__name__}")


def canonical_json(value: object) -> bytes:
    """The RFC 8785 canonical JSON of a JSON value, as UTF-8 bytes."""
    return _canonical_text(value).encode("utf-8")


def hash_json(value: object) -> Hash:
    """`sha256:` and the 64 lower-case hex digits of the SHA-256 of a value's canonical JSON."""
    return Hash("sha256:" + hashlib.sha256(canonical_json(value)).hexdigest())


# ---------------------------------------------------------------------------------------------
# shape(t): a type as a JSON Schema object (7.2, the table)
# ---------------------------------------------------------------------------------------------


def _unwrap_new_type(t: Any) -> Any:
    while isinstance(t, typing.NewType):
        t = t.__supertype__
    return t


def _is_frozen_dataclass(t: Any) -> bool:
    if not (isinstance(t, type) and dataclasses.is_dataclass(t)):
        return False
    return bool(getattr(t, "__dataclass_params__").frozen)  # noqa: B009 (a dataclass's own params)


def _field_types(t: type) -> dict[str, Any]:
    try:
        return typing.get_type_hints(t)
    except Exception as error:  # a name the annotation cannot resolve
        raise RegistryError("bad_shape") from error


def _shape(
    t: Any, bytes_ok: bool, seen: tuple[type, ...], fields_bytes_ok: bool = False
) -> dict[str, JsonValue]:
    """The schema of `t`; `bytes_ok` allows `t` to be `bytes`, and `fields_bytes_ok` allows a
    field of a frozen dataclass `t` to be."""
    if t is JsonValue:
        return {}
    if isinstance(t, typing.TypeAliasType):
        return _shape(t.__value__, bytes_ok, seen)
    if t is SecretText:
        return {"type": "string", "writeOnly": True}
    base = _unwrap_new_type(t)
    origin = get_origin(t)
    if origin is Literal:
        return {"enum": [cast(JsonValue, value) for value in get_args(t)]}
    if origin in (typing.Union, types.UnionType):
        return {"anyOf": [_shape(arg, bytes_ok, seen) for arg in get_args(t)]}
    if origin in (tuple, frozenset):
        args = get_args(t)
        if origin is tuple and (len(args) != 2 or args[1] is not Ellipsis):
            raise RegistryError("bad_shape")
        return {"type": "array", "items": _shape(args[0], False, seen)}
    if origin is Mapping:
        key, item = get_args(t)
        item_schema = _shape(item, False, seen)
        if get_origin(key) is Literal and all(isinstance(k, str) for k in get_args(key)):
            return {
                "type": "object",
                "propertyNames": _shape(key, False, seen),
                "additionalProperties": item_schema,
            }
        if _unwrap_new_type(key) is not str:
            raise RegistryError("bad_shape")
        return {"type": "object", "additionalProperties": item_schema}
    if t is None or t is type(None):
        return {"type": "null"}
    if base is bool:
        return {"type": "boolean"}
    if base is int:
        return {"type": "integer"}
    if base is float:
        return {"type": "number"}
    if base is str:
        return {"type": "string"}
    if base is UUID:
        return {"type": "string", "format": "uuid"}
    if base is datetime:
        return {"type": "string", "format": "date-time"}
    if base is bytes:
        if not bytes_ok:
            raise RegistryError("bad_shape")
        return {"type": "string", "contentEncoding": "binary"}
    if _is_frozen_dataclass(t):
        if t in seen:
            raise RegistryError("bad_shape")
        hints = _field_types(t)
        properties: dict[str, JsonValue] = {}
        required: list[JsonValue] = []
        for field in dataclasses.fields(t):
            properties[field.name] = _shape(hints[field.name], fields_bytes_ok, (*seen, t))
            if (
                field.default is dataclasses.MISSING
                and field.default_factory is dataclasses.MISSING
            ):
                required.append(field.name)
        return {
            "type": "object",
            "properties": properties,
            "required": required,
            "additionalProperties": False,
        }
    raise RegistryError("bad_shape")


def shape(t: type) -> dict[str, JsonValue]:
    """`shape(t)` of 7.2: the JSON Schema object (2020-12) of a type of the table. A frozen
    dataclass's own fields, and `bytes` itself, give the schema of the table; A1 holds where a
    `bytes` field may stand. Raises RegistryError("bad_shape") for a type outside the table."""
    return _shape(t, True, (), fields_bytes_ok=True)


def _check_shapes(entry: OperationEntry) -> None:
    """A1, step 7: both types are frozen dataclasses of the table; a `bytes` field only as the
    request's document field, and none in the reply."""
    if not _is_frozen_dataclass(entry.request) or not _is_frozen_dataclass(entry.reply):
        raise RegistryError("bad_shape", entry.name)
    try:
        hints = _field_types(entry.request)
        for field in dataclasses.fields(entry.request):
            _shape(hints[field.name], field.name == entry.document_field, (entry.request,))
        _shape(entry.reply, False, ())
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


def entry_facts_json(facts: EntryFacts) -> dict[str, JsonValue]:
    """One `EntryFacts` as 5.6 publishes it, `person_only` under the key `personOnly`."""
    return {
        "name": facts.name,
        "mode": facts.mode,
        "principals": list(facts.principals),
        "personOnly": facts.person_only,
        "features": list(facts.features),
        "owner": facts.owner,
        "request_schema": dict(facts.request_schema),
        "reply_schema": dict(facts.reply_schema),
        "summary": facts.summary,
        "group": facts.group,
        "surfaces": list(facts.surfaces),
        "document_field": facts.document_field,
        "local": facts.local,
        "contract_hash": facts.contract_hash,
    }


def code_facts_json(facts: CodeFacts) -> dict[str, JsonValue]:
    """One `CodeFacts` as 5.6 publishes it."""
    return {
        "code": facts.code,
        "owner": facts.owner,
        "kind": facts.kind,
        "retry_safe": facts.retry_safe,
        "status": facts.status,
        "exit": facts.exit,
        "meaning": facts.meaning,
        "remedy": facts.remedy,
    }


def _hashed_json(
    entries: Mapping[str, EntryFacts], codes: Mapping[str, CodeFacts]
) -> dict[str, JsonValue]:
    """What the registry hash is taken over: `entries` and `codes`, each as 5.6 publishes it."""
    return {
        "entries": {name: entry_facts_json(facts) for name, facts in entries.items()},
        "codes": {code: code_facts_json(facts) for code, facts in codes.items()},
    }


def registry_hash(entries: Mapping[str, EntryFacts], codes: Mapping[str, CodeFacts]) -> Hash:
    """A2, `snapshot` step 3: the hash over the entries and the codes, never over the release."""
    return hash_json(_hashed_json(entries, codes))


def snapshot_json(snapshot: RegistrySnapshot) -> dict[str, JsonValue]:
    """The published registry, `registry.json` (5.6), as a JSON object; written as RFC 8785
    canonical JSON with `canonical_json`."""
    return {
        "release": snapshot.release,
        **_hashed_json(snapshot.entries, snapshot.codes),
        "registry_hash": snapshot.registry_hash,
    }


def _strings(value: object) -> tuple[str, ...]:
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise ValueError("a list of strings was expected")
    return tuple(value)


def _schema(value: object) -> Mapping[str, JsonValue]:
    if not isinstance(value, dict):
        raise ValueError("a schema object was expected")
    return cast(Mapping[str, JsonValue], value)


def snapshot_from_json(document: object) -> RegistrySnapshot:
    """A published `registry.json`, read back (`missionctl`; the API's earlier releases). Its hash
    is taken again and compared: a file whose `registry_hash` is not the hash of its own entries
    and codes raises ValueError, as one that does not have 5.6's form does."""
    if not isinstance(document, dict):
        raise ValueError("registry.json is not an object")
    try:
        entries = {
            name: EntryFacts(
                name=item["name"],
                mode=cast(OperationMode, item["mode"]),
                principals=cast(tuple[PrincipalKind, ...], _strings(item["principals"])),
                person_only=bool(item["personOnly"]),
                features=_strings(item["features"]),
                owner=item["owner"],
                request_schema=_schema(item["request_schema"]),
                reply_schema=_schema(item["reply_schema"]),
                summary=item["summary"],
                group=cast(ToolGroup | None, item["group"]),
                surfaces=cast(tuple[Surface, ...], _strings(item["surfaces"])),
                document_field=item["document_field"],
                local=bool(item["local"]),
                contract_hash=Hash(item["contract_hash"]),
            )
            for name, item in document["entries"].items()
        }
        codes = {
            code: CodeFacts(
                code=item["code"],
                owner=item["owner"],
                kind=cast(FailureKind, item["kind"]),
                retry_safe=bool(item["retry_safe"]),
                status=int(item["status"]),
                exit=int(item["exit"]),
                meaning=item["meaning"],
                remedy=item["remedy"],
            )
            for code, item in document["codes"].items()
        }
        release, stated = str(document["release"]), Hash(document["registry_hash"])
    except (KeyError, TypeError, AttributeError) as error:
        raise ValueError(f"registry.json does not have the form of 5.6: {error!r}") from error
    if registry_hash(entries, codes) != stated:
        raise ValueError("registry.json: registry_hash is not the hash of its entries and codes")
    return RegistrySnapshot(release=release, entries=entries, codes=codes, registry_hash=stated)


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
        request_types = _field_types(entry.request)
        request_fields = {field.name for field in dataclasses.fields(entry.request)}
        if entry.document_field is not None and (
            entry.document_field not in request_fields
            or _unwrap_new_type(request_types[entry.document_field]) is not bytes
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
