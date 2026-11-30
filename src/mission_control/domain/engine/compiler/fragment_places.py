"""Where a schema fragment applies, and what its pointer patterns reach (03, 7.4).

A fragment applies to `kind:<kind>`, for the own fields of a stage of that kind, or to one of seven
places of the base schema: `manifest`, `workflow`, `workflow_input`, `stage`, `environment`,
`binding`, `output`. A pointer pattern is a manifest pointer relative to the place, in which `*`
stands for every entry of a list. Pure.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from mission_control.domain.engine.compiler.manifest_pointer import (
    PathPart,
    entry_name,
    pointer_of,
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


def _node(document: object, path: Sequence[PathPart]) -> object:
    node = document
    for part in path:
        if isinstance(node, Mapping):
            node = node.get(part)
        elif isinstance(node, list) and isinstance(part, int) and 0 <= part < len(node):
            node = node[part]
        else:
            return None
    return node


def places(state: Compilation, applies_to: str) -> list[Place]:
    document = state.document
    real = [s for s in state.stages if s.expanded_from is None]
    if applies_to.startswith("kind:"):
        kind = applies_to.removeprefix("kind:")
        return [Place(s.path, s) for s in real if s.decl.kind == kind]
    if applies_to == "manifest":
        return [Place((), None)]
    if applies_to == "workflow":
        return [Place(("workflow",), None)] if state.host is None else []
    if applies_to == "workflow_input":
        inputs = _node(document, ("workflow", "inputs"))
        count = len(inputs) if isinstance(inputs, list) else 0
        return [Place(("workflow", "inputs", i), None) for i in range(count)]
    if applies_to == "stage":
        return [Place(s.path, s) for s in real]
    out: list[Place] = []
    if applies_to == "environment":
        if state.host is None and isinstance(_node(document, ("workflow", "environment")), Mapping):
            out.append(Place(("workflow", "environment"), None))
        for s in real:
            if isinstance(_node(document, (*s.path, "environment")), Mapping):
                out.append(Place((*s.path, "environment"), s))
        return out
    field = {"binding": "inputs", "output": "outputs"}.get(applies_to)
    if field is None:
        return out
    for s in real:
        entries = _node(document, (*s.path, field))
        for i in range(len(entries) if isinstance(entries, list) else 0):
            out.append(Place((*s.path, field, i), s))
    return out


def match(state: Compilation, place: Place, pattern: str) -> list[Match]:
    """Every value the pattern reaches at the place, in the document's order."""
    found: list[tuple[tuple[PathPart, ...], object]] = [
        (place.path, _node(state.document, place.path))
    ]
    for token in [t for t in pattern.split("/") if t]:
        nxt: list[tuple[tuple[PathPart, ...], object]] = []
        for path, node in found:
            if token == "*" and isinstance(node, list):  # noqa: S105 (a pattern, not a secret)
                nxt += [((*path, i), entry) for i, entry in enumerate(node)]
            elif isinstance(node, Mapping) and token in node:
                nxt.append(((*path, token), node[token]))
            elif isinstance(node, list):
                for i, entry in enumerate(node):
                    if entry_name(entry) == token or (token.isdigit() and int(token) == i):
                        nxt.append(((*path, i), entry))
                        break
        found = nxt
    return [Match(p, pointer_of(state.document, p), v, place.stage) for p, v in found]


def matches(state: Compilation, applies_to: str, pattern: str) -> list[Match]:
    out: list[Match] = []
    for place in places(state, applies_to):
        out += match(state, place, pattern)
    return out


def value_at(state: Compilation, path: Sequence[PathPart]) -> Any:
    return _node(state.document, path)
