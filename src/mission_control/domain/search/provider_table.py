"""The versioned Provider table, loaded once from release file bytes (06 section 7.5, A6)."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from types import MappingProxyType
from typing import Literal, cast, get_args

from mission_control.domain.agents.lifecycle_events import LIFECYCLE_EVENTS, cell_key
from mission_control.domain.engine.canonical_json import Hash, hash_canonical
from mission_control.domain.engine.compiler.compile_types import (
    Cell,
    CellLevel,
    ProofState,
    ProviderCells,
    ProviderSchemaSubset,
    ProviderTableSlice,
    Stability,
)
from mission_control.domain.engine.compiler.manifest_types import Ref
from mission_control.domain.engine.compiler.yaml_document import (
    ParsedDocument,
    YamlRefusal,
    read_document,
)

CapabilityClass = Literal["guarantee", "experience", "bound"]
SessionClass = Literal["in_process", "sandbox", "remote"]
GROUPS = (
    "into_stage",
    "out_of_stage",
    "rules_and_hooks",
    "risk",
    "data",
    "session",
    "window",
    "live_view",
    "subagents",
    "given",
    "record",
    "effects",
    "wake",
)
UNITS = ("bytes", "seconds", "tokens", "characters", "levels", "sessions")


@dataclass(frozen=True)
class Capability:
    key: str
    group: str
    klass: CapabilityClass
    unit: str | None
    routes: tuple[str, ...]


@dataclass(frozen=True)
class StoredCell:
    key: str
    level: CellLevel
    limit: int | None
    route: str | None
    stability: Stability
    proof_state: ProofState
    suite: str | None
    run: str | None
    at: str | None
    enforcement: str | None
    detail: str | None


@dataclass(frozen=True)
class ProviderRow:
    provider: str
    pin: str
    session_class: SessionClass
    runnable: bool
    schema_subset: frozenset[str]
    set_aside: tuple[tuple[str, str], ...]
    cells: Mapping[str, StoredCell]


@dataclass(frozen=True)
class ProviderTable:
    version: Hash
    _capabilities: tuple[Capability, ...]
    _rows: Mapping[str, ProviderRow]

    def capabilities(self) -> tuple[Capability, ...]:
        return self._capabilities

    def providers(self) -> tuple[str, ...]:
        return tuple(sorted(self._rows))

    def row(self, provider: str) -> ProviderRow | None:
        return self._rows.get(provider)

    def cells_for_compile(self, provider: str) -> ProviderCells | None:
        row = self.row(provider)
        if row is None:
            return None
        cells = {}
        for capability in self._capabilities:
            cell = row.cells[capability.key]
            cells[cell.key] = Cell(
                cell.key,
                cell.level,
                cell.proof_state,
                capability.klass == "guarantee",
                cell.enforcement,
                cell.stability,
                cell.limit,
            )
        return ProviderCells(Ref(f"{provider}@{row.pin}"), row.pin, cells)

    def qualified(self, provider: str) -> bool:
        row = self.row(provider)
        return (
            row is not None
            and bool(row.cells)
            and all(cell.proof_state == "qualified" for cell in row.cells.values())
        )


class ProviderTableReader:
    """The compiler projection of the loaded release table (06, 7.5)."""

    def __init__(self, table: ProviderTable) -> None:
        self.table = table

    async def list_providers(self) -> Sequence[str]:
        return self.table.providers()

    async def read_cells(self, providers: Sequence[str]) -> ProviderTableSlice:
        cells = {key: self.table.cells_for_compile(key) for key in providers}
        subsets = {
            key: ProviderSchemaSubset(projection.provider, row.schema_subset)
            for key, projection in cells.items()
            if projection is not None and (row := self.table.row(key)) is not None
        }
        return ProviderTableSlice(self.table.version, cells, subsets)


class ProviderTableError(ValueError):
    def __init__(self, code: str, file: str, key: str, reason: str) -> None:
        self.code, self.file, self.key, self.reason = code, file, key, reason
        super().__init__(f"{code}: {file} at {key}: {reason}")


@dataclass(frozen=True)
class _Fields:
    file: str
    key: str
    data: Mapping[str, object]

    def invalid(self, field: str, reason: str, *, internal: bool = False) -> ProviderTableError:
        location = ".".join(part for part in (self.key, field) if part)
        return ProviderTableError(
            "INTERNAL_ERROR" if internal else "PROVIDER_TABLE_INVALID", self.file, location, reason
        )

    def keys(self, allowed: str) -> None:
        unknown = sorted(self.data.keys() - allowed.split())
        if unknown:
            raise self.invalid(unknown[0], "unknown_key")

    def get[T](self, name: str, kind: type[T]) -> T:
        value = self.data.get(name)
        if not isinstance(value, kind) or (kind is int and isinstance(value, bool)):
            raise self.invalid(name, "wrong_type")
        return value

    def strings(self, name: str) -> tuple[str, ...]:
        items = self.get(name, list)
        if not all(isinstance(item, str) for item in items):
            raise self.invalid(name, "wrong_type")
        return tuple(items)

    def choice(self, name: str, allowed: tuple[str, ...]) -> str:
        value = self.get(name, str)
        if value not in allowed:
            raise self.invalid(name, "unknown_value")
        return value

    def nested(self, name: str, value: object) -> _Fields:
        if not isinstance(value, dict):
            raise self.invalid(name, "wrong_type")
        return _Fields(self.file, ".".join(p for p in (self.key, name) if p), value)


def _parse(files: Mapping[str, bytes], file: str) -> ParsedDocument:
    if file not in files:
        raise ProviderTableError("INTERNAL_ERROR", file, "", "missing_file")
    document = read_document(files[file])
    if isinstance(document, YamlRefusal):
        key = ".".join(map(str, (*document.path, document.key))).strip(".")
        raise ProviderTableError("INTERNAL_ERROR", file, key, document.reason)
    return document


def _capabilities(fields: _Fields) -> dict[str, Capability]:
    fields.keys("capabilities")
    result: dict[str, Capability] = {}
    for index, value in enumerate(fields.get("capabilities", list)):
        row = fields.nested(f"capabilities.{index}", value)
        row.keys("key group class unit routes")
        key = row.get("key", str)
        if not re.fullmatch(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)*", key):
            raise row.invalid("key", "unknown_value")
        if key in result:
            raise row.invalid("key", "duplicate_key", internal=True)
        result[key] = Capability(
            key,
            row.choice("group", GROUPS),
            cast(CapabilityClass, row.choice("class", get_args(CapabilityClass))),
            row.choice("unit", UNITS) if "unit" in row.data else None,
            row.strings("routes") if "routes" in row.data else (),
        )
    for event in LIFECYCLE_EVENTS:
        key = cell_key(event)
        if key not in result:
            raise fields.invalid(f"capabilities.{key}", "cell_mismatch", internal=True)
    return result


def _read_cell(
    row: _Fields, cap: Capability, quoted_at: bool, pin: str, files: Mapping[str, bytes]
) -> StoredCell:
    row.keys("level limit route stability proof_state suite run at enforcement detail")
    level = cast(CellLevel, row.choice("level", get_args(CellLevel)))
    proof = cast(ProofState, row.choice("proof_state", get_args(ProofState)))
    stability = cast(Stability, row.choice("stability", get_args(Stability)))
    limit = row.get("limit", int) if "limit" in row.data else None
    route = row.get("route", str) if "route" in row.data else None
    if limit is not None and cap.unit is None:
        raise row.invalid("limit", "unit_missing", internal=True)
    if route is not None and route not in cap.routes:
        raise row.invalid("route", "route_outside_capability", internal=True)
    if proof == "not_read" and level != "absent":
        raise row.invalid("level", "not_read_level")
    at, suite, run, detail = (
        row.get(name, str) if name in row.data else None
        for name in ("at", "suite", "run", "detail")
    )
    if at is not None or proof != "not_read":
        if not quoted_at or at is None or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", at):
            raise row.invalid("at", "quoted_date", internal=True)
        try:
            date.fromisoformat(at)
        except ValueError as exc:
            raise row.invalid("at", "quoted_date", internal=True) from exc
    if proof in ("tested", "integrated", "qualified"):
        for name, evidence in (("suite", suite), ("run", run)):
            if not evidence:
                raise row.invalid(name, "missing_evidence", internal=True)
    if proof == "qualified":
        try:
            evidence_file = json.loads(files[run or ""])
        except (KeyError, ValueError, UnicodeError) as exc:
            raise row.invalid("run", "missing_evidence", internal=True) from exc
        if not isinstance(evidence_file, dict) or evidence_file.get("pin") != pin:
            raise row.invalid("run", "evidence_pin", internal=True)
    enforcement = (
        row.choice("enforcement", ("budget_and_limiter", "effect_unit"))
        if "enforcement" in row.data
        else None
    )
    return StoredCell(
        cap.key, level, limit, route, stability, proof, suite, run, at, enforcement, detail
    )


def _provider(
    fields: _Fields,
    document: ParsedDocument,
    files: Mapping[str, bytes],
    capabilities: Mapping[str, Capability],
) -> ProviderRow:
    fields.keys("provider pin session_class runnable schema_subset set_aside cells")
    name = fields.get("provider", str)
    if fields.file != f"providers/{name.removeprefix('provider:')}.yaml" or not name.startswith(
        "provider:"
    ):
        raise fields.invalid("provider", "unknown_value")
    pin = fields.get("pin", str)
    raw_cells = fields.get("cells", dict)
    difference = sorted(raw_cells.keys() ^ capabilities.keys())
    if difference:
        raise fields.invalid(f"cells.{difference[0]}", "cell_mismatch", internal=True)
    lines = files[fields.file].decode("utf-8").splitlines(keepends=True)
    cells: dict[str, StoredCell] = {}
    for key, cap in capabilities.items():
        position = document.positions.get(("cells", key, "at"))
        quoted_at = False
        if position is not None:
            line, column = position
            quoted_at = lines[line][column : column + 1] in ("'", '"')
        cells[key] = _read_cell(
            fields.nested(f"cells.{key}", raw_cells[key]), cap, quoted_at, pin, files
        )
    set_aside: list[tuple[str, str]] = []
    for index, value in enumerate(fields.get("set_aside", list)):
        item = fields.nested(f"set_aside.{index}", value)
        item.keys("case ticket")
        set_aside.append((item.get("case", str), item.get("ticket", str)))
    return ProviderRow(
        name,
        pin,
        cast(SessionClass, fields.choice("session_class", get_args(SessionClass))),
        fields.get("runnable", bool),
        frozenset(fields.strings("schema_subset")),
        tuple(set_aside),
        MappingProxyType(cells),
    )


def load_provider_table(files: Mapping[str, bytes]) -> ProviderTable:
    """Load release files and validate each qualified cell against its evidence."""
    cap_file = "capabilities.yaml"
    document = _parse(files, cap_file)
    capabilities = _capabilities(_Fields(cap_file, "", document.value))
    providers: dict[str, ProviderRow] = {}
    provider_data: dict[str, object] = {}
    for file in sorted(files):
        if not re.fullmatch(r"providers/[^/]+\.yaml", file):
            continue
        provider = _parse(files, file)
        row = _provider(_Fields(file, "", provider.value), provider, files, capabilities)
        providers[row.provider] = row
        provider_data[row.provider] = provider.value
    version = hash_canonical(
        {"capabilities": document.value["capabilities"], "providers": provider_data}
    )
    return ProviderTable(version, tuple(capabilities.values()), MappingProxyType(providers))
