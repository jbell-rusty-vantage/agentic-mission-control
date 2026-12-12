"""The one runner of the Operation registry's table of cases (specification 01, section 18.4).

Each case is one file of `cases/`, named for the behaviour it earns, with a `group`, what is given,
and what is expected. The runner builds what the case gives and compares; it never computes an
expected value.

What a case gives:

- An entry is `system_status`'s spec with its domain's owner and group, with the case's changes
  over it (`entry`, or each item of a list of entries): `owner` and `group` (the facts its domain
  gives it), `principals` (the spec's `callers`), or any other field of the spec by its name;
  `principals`, `features` and
  `surfaces` as lists; `request` and `reply` as types; `local: true` for a local handler (one
  function, the same in every case); `summary` may be `{repeat: <text>, times: <n>}`.
- A type is a word (`str`, `int`, `float`, `bool`, `None`, `UUID`, `datetime`, `bytes`,
  `JsonValue`, `NewType[str]`, `NewType[UUID]`, and the types outside 7.2's table `set[str]`,
  `list[str]`, `dict[str, str]`, `object`), or a mapping: `{Literal: [...]}`, `{tuple: T}`,
  `{frozenset: T}`, `{Mapping: [K, T]}`, `{union: [A, B]}`, or `{dataclass: <name>, fields:
  [{name, type, default?}], frozen: <bool, default true>}`.
- A code is `{code, owner, kind, retry_safe, meaning, remedy}`, with `status` and `exit` where the
  case states them, made with `code_facts`.

The groups:

- `register`: `before` (a list of `{register: <entry>}` and `snapshot`), `local_operations` (lines
  `{name, request: entry | <type>, document_field, local: entry | other}`), `entry`; then `raises:
  <reason>` or `registers: true`.
- `shape`: `type`; then `schema`.
- `contract_hash`: `entry`; then `hash` (and `facts` with `facts_json`, the canonical JSON of the
  facts as written) or `differs: <bool>`, against the hash of `base` (`SHOW_STATUS` when the case
  gives none). Here the principals keep the order the case writes them in.
- `snapshot`: `orders` (each `{entries, codes}`, one registry each), then `same_hash: true`;
  or `entries` and `codes`, then `raises`, or `text` (the file `registry.json`) and `registry_hash`.
- `changed_since`: `old` and `new` entries, `new_hash` where the case gives one; then `changes`.
- `reads_compatible`: `old` and `new` lists of entries; then `breaks`.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field, make_dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, NewType
from uuid import UUID

import pytest
import yaml

from mission_control.application.system import system_handlers
from mission_control.application.system.system_surface import SYSTEM_STATUS
from mission_control.domain.surface.compatibility import changed_since, reads_compatible
from mission_control.domain.surface.edge_types import (
    CodeFacts,
    Hash,
    JsonValue,
    LocalOperation,
    RegistryError,
    ToolGroup,
)
from mission_control.domain.surface.materialize import mcp_group
from mission_control.domain.surface.operation_registry import (
    OperationRegistry,
    code_facts,
    contract_hash,
)
from mission_control.domain.surface.operation_spec import OperationSpec
from mission_control.domain.surface.registry_json import canonical_json
from mission_control.domain.surface.schema_shape import shape
from mission_control.domain.surface.snapshot_file import (
    registry_hash,
    snapshot_from_json,
    snapshot_json,
)

CASES = Path(__file__).resolve().parent / "cases"
Case = dict[str, Any]

TextId = NewType("TextId", str)
ThingId = NewType("ThingId", UUID)
_WORDS: dict[str, Any] = {
    "str": str,
    "int": int,
    "float": float,
    "bool": bool,
    "None": None,
    "UUID": UUID,
    "datetime": datetime,
    "bytes": bytes,
    "JsonValue": JsonValue,
    "NewType[str]": TextId,
    "NewType[UUID]": ThingId,
    "set[str]": set[str],
    "list[str]": list[str],
    "dict[str, str]": dict[str, str],
    "object": object,
}


def _local(request: Any) -> Any:
    return None


def _other_local(request: Any) -> Any:
    return None


def build_type(expression: Any) -> Any:
    if isinstance(expression, str):
        return _WORDS[expression]
    if "Literal" in expression:  # a float of the case among them
        return Literal[tuple(expression["Literal"])]
    if "tuple" in expression:
        return tuple[build_type(expression["tuple"]), ...]
    if "frozenset" in expression:
        return frozenset[build_type(expression["frozenset"])]
    if "Mapping" in expression:
        key, item = expression["Mapping"]
        return Mapping[build_type(key), build_type(item)]
    if "union" in expression:
        parts = [build_type(part) for part in expression["union"]]
        union = parts[0]
        for part in parts[1:]:
            union = union | part
        return union
    fields = []
    for item in expression.get("fields", []):
        kind = build_type(item["type"])
        if "default" in item:
            fields.append((item["name"], kind, field(default=item["default"])))
        else:
            fields.append((item["name"], kind))
    return make_dataclass(expression["dataclass"], fields, frozen=expression.get("frozen", True))


@dataclass(frozen=True)
class Entry:
    """What a case registers: a spec, and the owner and group its domain would give it."""

    spec: OperationSpec
    owner: str
    group: ToolGroup | None

    @property
    def name(self) -> str:
        return self.spec.name


SHOW_STATUS = Entry(
    SYSTEM_STATUS,
    system_handlers.DOMAIN.title,
    mcp_group(SYSTEM_STATUS, system_handlers.DOMAIN),
)


def register(registry: OperationRegistry, entry: Entry) -> None:
    registry.register(entry.spec, owner=entry.owner, group=entry.group)


def build_entry(changes: Mapping[str, Any] | None) -> Entry:
    values: dict[str, Any] = {}
    owner, group = SHOW_STATUS.owner, SHOW_STATUS.group
    for key, value in (changes or {}).items():
        if key == "owner":
            owner = value
        elif key == "group":
            group = value
        elif key == "principals":
            values["callers"] = frozenset(value)
        elif key == "surfaces":
            values[key] = frozenset(value)
        elif key == "features":
            values[key] = tuple(value)
        elif key in ("request", "reply"):
            values[key] = build_type(value)
        elif key == "local":
            values[key] = _local if value else None
        elif key == "summary" and isinstance(value, dict):
            values[key] = value["repeat"] * value["times"]
        else:
            values[key] = value
    return Entry(replace(SHOW_STATUS.spec, **values), owner, group)


def build_codes(items: list[Mapping[str, Any]]) -> list[CodeFacts]:
    return [
        code_facts(
            item["code"],
            item["owner"],
            item["kind"],
            item["retry_safe"],
            item["meaning"],
            item["remedy"],
            status=item.get("status"),
            exit=item.get("exit"),
        )
        for item in items
    ]


def build_registry(entries: list[Mapping[str, Any]]) -> OperationRegistry:
    registry = OperationRegistry()
    for changes in entries:
        register(registry, build_entry(changes))
    return registry


def run_register(case: Case) -> None:
    entry = build_entry(case.get("entry"))
    lines: dict[str, LocalOperation] = {}
    for line in case.get("local_operations", []):
        request = entry.spec.request if line["request"] == "entry" else build_type(line["request"])
        local = _local if line["local"] == "entry" else _other_local
        lines[line["name"]] = LocalOperation(line["name"], request, line["document_field"], local)
    registry = OperationRegistry(local_operations=lines)
    for step in case.get("before", []):
        if step == "snapshot":
            registry.snapshot("dev", [])
        else:
            register(registry, build_entry(step["register"]))
    if "raises" in case:
        with pytest.raises(RegistryError) as raised:
            register(registry, entry)
        assert raised.value.reason == case["raises"]
    else:
        register(registry, entry)
        assert case["registers"] is True
        assert registry.get(entry.name) is entry.spec


def run_shape(case: Case) -> None:
    assert shape(build_type(case["type"])) == case["schema"]


def in_given_order(changes: Mapping[str, Any] | None) -> OperationSpec:
    """A spec whose callers keep the order the case writes them (a tuple, not a set), so that a
    case can hold the hash to that order."""
    spec = build_entry(changes).spec
    if changes and "principals" in changes:
        spec = replace(spec, callers=tuple(changes["principals"]))
    return spec


def run_contract_hash(case: Case) -> None:
    entry = in_given_order(case.get("entry"))
    if "hash" in case:
        assert canonical_json(case["facts"]).decode("utf-8") == case["facts_json"]
        assert contract_hash(entry) == case["hash"]
    else:
        against = in_given_order(case.get("base"))
        assert (contract_hash(entry) != contract_hash(against)) is case["differs"]


def run_snapshot(case: Case) -> None:
    if "orders" in case:
        hashes = {
            build_registry(order["entries"])
            .snapshot("dev", build_codes(order["codes"]))
            .registry_hash
            for order in case["orders"]
        }
        assert (len(hashes) == 1) is case["same_hash"]
        return
    registry = build_registry(case["entries"])
    if "raises" in case:
        with pytest.raises(RegistryError) as raised:
            registry.snapshot(case["release"], build_codes(case["codes"]))
        assert raised.value.reason == case["raises"]
        return
    snapshot = registry.snapshot(case["release"], build_codes(case["codes"]))
    text = canonical_json(snapshot_json(snapshot)).decode("utf-8")
    assert text == case["text"]
    assert snapshot.registry_hash == case["registry_hash"]
    loaded = snapshot_from_json(json.loads(text))
    assert registry_hash(loaded.entries, loaded.codes) == case["registry_hash"]


def facts_of(changes: Mapping[str, Any]) -> Any:
    entry = build_entry(changes)
    registry = OperationRegistry()
    register(registry, entry)
    return registry.snapshot("dev", []).entries[entry.name]


def run_changed_since(case: Case) -> None:
    old, new = facts_of(case["old"]), facts_of(case["new"])
    if "new_hash" in case:
        new = replace(new, contract_hash=Hash(case["new_hash"]))
    assert list(changed_since(old, new)) == case["changes"]


def run_reads_compatible(case: Case) -> None:
    old = build_registry(case["old"]).snapshot("0.1.0", [])
    new = build_registry(case["new"]).snapshot("0.2.0", [])
    assert list(reads_compatible(old, new)) == case["breaks"]


RUNNERS = {
    "register": run_register,
    "shape": run_shape,
    "contract_hash": run_contract_hash,
    "snapshot": run_snapshot,
    "changed_since": run_changed_since,
    "reads_compatible": run_reads_compatible,
}


def list_cases() -> list[Any]:
    found = []
    for path in sorted(CASES.glob("*.yaml")):
        case = yaml.safe_load(path.read_text(encoding="utf-8"))
        found.append(pytest.param(case, id=f"{case['group']}:{path.stem}"))
    return found


@pytest.mark.parametrize("case", list_cases())
def test_operation_registry_table(case: Case) -> None:
    RUNNERS[case["group"]](case)
