"""The sandbox provider table and the installation's named recipes (10, 7.11; FV-D263).

Pure apart from reading the release's own data files under `table_data/`. A cell is used only at
its declared level and only once a conformance case against the real sandbox provider qualified
it (R-10-4).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache
from importlib.resources import files
from typing import Literal, cast

import yaml

from mission_control.domain.sandbox.sandbox_rules import Recipe, SizeName

CellLevel = Literal["native", "emulated", "absent"]
CellProof = Literal["documented", "qualified"]
CELLS = (
    "build_from_recipe",
    "snapshot_restore",
    "stop_resume",
    "named_sizes",
    "network_allow_list",
    "keys_outside",
    "files_in_out",
    "locked_network",
)


@dataclass(frozen=True)
class AbilityCell:
    level: CellLevel
    proof_state: CellProof
    at: str
    detail: str


@dataclass(frozen=True)
class SandboxProviderEntry:
    key: str
    hosted: bool
    needs_secret: str | None
    largest: SizeName
    stand_in: bool
    cells: Mapping[str, AbilityCell]


def judge_ability(cell: AbilityCell | None) -> Literal["absent", "not_qualified"] | None:
    if cell is None or cell.level == "absent":
        return "absent"
    if cell.proof_state != "qualified":
        return "not_qualified"
    return None


def parse_entry(text: str) -> SandboxProviderEntry:
    doc = yaml.safe_load(text)
    cells = {
        name: AbilityCell(
            cast(CellLevel, cell["level"]),
            cast(CellProof, cell["proof_state"]),
            str(cell["at"]),
            str(cell["detail"]),
        )
        for name, cell in doc["cells"].items()
    }
    if set(cells) != set(CELLS):
        raise ValueError(f"{doc['key']}: the cells are {sorted(cells)}")
    return SandboxProviderEntry(
        str(doc["key"]),
        bool(doc["hosted"]),
        doc.get("needs_secret"),
        cast(SizeName, doc["largest"]),
        bool(doc.get("stand_in", False)),
        cells,
    )


def _data() -> object:
    return files("mission_control.domain.sandbox").joinpath("table_data")


@cache
def sandbox_providers() -> Mapping[str, SandboxProviderEntry]:
    folder = _data().joinpath("sandbox_providers")  # type: ignore[attr-defined]
    found = {}
    for item in sorted(folder.iterdir(), key=lambda p: p.name):
        if item.name.endswith(".yaml"):
            entry = parse_entry(item.read_text(encoding="utf-8"))
            found[entry.key] = entry
    return found


@cache
def named_recipes() -> Mapping[str, Recipe]:
    folder = _data().joinpath("recipes")  # type: ignore[attr-defined]
    found = {}
    for item in sorted(folder.iterdir(), key=lambda p: p.name):
        if item.name.endswith(".yaml"):
            doc = yaml.safe_load(item.read_text(encoding="utf-8"))
            found[str(doc["name"])] = Recipe(str(doc["image"]), tuple(doc.get("setup") or ()))
    return found
