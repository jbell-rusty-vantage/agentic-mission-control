"""Where a schema fragment applies, and what its pointer patterns reach (03, 7.4).

A fragment applies to `kind:<kind>`, for the own fields of a stage of that kind, or to one of seven
places of the base schema: `manifest`, `workflow`, `workflow_input`, `stage`, `environment`,
`binding`, `output`. A pointer pattern is a manifest pointer relative to the place, read by the
one resolver of `manifest_pointer`. Pure.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

from mission_control.domain.engine.compiler.base_schema import KIND_PLACE
from mission_control.domain.engine.compiler.manifest_pointer import (
    PathPart,
    make_pointer,
    match_tokens,
    walk_path,
)
from mission_control.domain.engine.compiler.manifest_types import JsonPointer

if TYPE_CHECKING:
    from mission_control.domain.engine.compiler.compile_state import Compilation, PlannedStage


@dataclass(frozen=True)
class Place:
    """One place a fragment applies to: its path in the document, and the stage it belongs to."""

    path: tuple[PathPart, ...]
    stage: PlannedStage | None


@dataclass(frozen=True)
class Match:
    """What a pointer pattern reaches at one place."""

    path: tuple[PathPart, ...]
    where: JsonPointer
    value: object
    stage: PlannedStage | None


def list_places(state: Compilation, applies_to: str) -> list[Place]:
    document = state.document
    real = [s for s in state.stages if s.expanded_from is None]
    if applies_to.startswith(KIND_PLACE):
        kind = applies_to.removeprefix(KIND_PLACE)
        return [Place(s.path, s) for s in real if s.decl.kind == kind]
    if applies_to == "manifest":
        return [Place((), None)]
    if applies_to == "workflow":
        return [Place(("workflow",), None)] if state.host is None else []
    if applies_to == "workflow_input":
        inputs = walk_path(document, ("workflow", "inputs"))
        count = len(inputs) if isinstance(inputs, list) else 0
        return [Place(("workflow", "inputs", i), None) for i in range(count)]
    if applies_to == "stage":
        return [Place(s.path, s) for s in real]
    out: list[Place] = []
    if applies_to in {"environment", "workflow_environment"}:
        workflow_environment = walk_path(document, ("workflow", "environment"))
        if state.host is None and isinstance(workflow_environment, Mapping):
            out.append(Place(("workflow", "environment"), None))
        if applies_to == "workflow_environment":
            return out
        for s in real:
            if isinstance(walk_path(document, (*s.path, "environment")), Mapping):
                out.append(Place((*s.path, "environment"), s))
        return out
    field = {"binding": "inputs", "output": "outputs"}.get(applies_to)
    if field is None:
        return out
    for s in real:
        entries = walk_path(document, (*s.path, field))
        for i in range(len(entries) if isinstance(entries, list) else 0):
            out.append(Place((*s.path, field, i), s))
    return out


def match_pattern(state: Compilation, place: Place, pattern: str) -> list[Match]:
    """Every value the pattern reaches at the place, in the document's order."""
    return [
        Match(path, make_pointer(state.document, path), value, place.stage)
        for path, value in match_tokens(state.document, place.path, pattern)
    ]


def find_matches(state: Compilation, applies_to: str, pattern: str) -> list[Match]:
    out: list[Match] = []
    for place in list_places(state, applies_to):
        out += match_pattern(state, place, pattern)
    return out
