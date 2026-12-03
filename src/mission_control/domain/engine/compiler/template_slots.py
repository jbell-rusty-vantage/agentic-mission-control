"""Spec 21 template declarations and the locations of unfilled string slots."""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import TYPE_CHECKING

from mission_control.domain.engine.compiler.findings import make_draft
from mission_control.domain.engine.compiler.manifest_pointer import (
    PathPart,
    make_pointer,
    walk_path,
)
from mission_control.domain.engine.compiler.registry.registered_check import StaticFragment

if TYPE_CHECKING:
    from mission_control.domain.engine.compiler.compile_state import Compilation

MARKER = re.compile(r"\{\{([a-z][a-z0-9_]*)\}\}")
SLOTS = StaticFragment(
    owner="21",
    applies_to="manifest",
    document={
        "properties": {
            "slots": {
                "type": "object",
                "propertyNames": {"pattern": "^[a-z][a-z0-9_]*$"},
                "additionalProperties": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["description", "example"],
                    "properties": {"description": {"type": "string"}, "example": {}},
                },
            }
        }
    },
)


def markers(
    value: object, path: tuple[PathPart, ...]
) -> Iterator[tuple[tuple[PathPart, ...], str]]:
    if isinstance(value, str):
        for name in dict.fromkeys(MARKER.findall(value)):
            yield path, name
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from markers(item, (*path, index))
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from markers(item, (*path, key))


def check_slots(state: Compilation) -> None:
    declarations = state.document.get("slots", {})
    if not isinstance(declarations, dict):
        return
    previews: dict[tuple[PathPart, ...], str] = {}
    for key, value in state.document.items():
        if key == "slots":
            continue
        for path, name in markers(value, (key,)):
            where = make_pointer(state.document, path)
            if name in declarations:
                declaration = declarations[name]
                original = walk_path(state.document, path)
                if isinstance(original, str) and isinstance(declaration, dict):
                    example = declaration.get("example")
                    if isinstance(example, (str, int, float, bool)):
                        previews[path] = previews.get(path, original).replace(
                            "{{" + name + "}}", str(example)
                        )
                finding = make_draft(
                    "SLOT_UNFILLED",
                    None,
                    where,
                    f"Slot {name} is unfilled.",
                    "A template slot still needs a value.",
                    "Fill the named slot.",
                )
            else:
                finding = make_draft(
                    "SCHEMA_INVALID",
                    "bad_value",
                    where,
                    f"Template slot {name} has no declaration.",
                    "The template declares each marker it uses.",
                    "Declare the slot or replace its marker.",
                )
            state.add(finding, step=1)
    # Run downstream structural checks on a preview. Findings keep the submitted
    # pointer and document hash. An open slot always prevents a lock or executable IR.
    for path, preview in previews.items():
        parent = walk_path(state.document, path[:-1])
        last = path[-1]
        if isinstance(parent, dict):
            parent.update({last: preview})
        elif isinstance(parent, list) and isinstance(last, int):
            parent[last] = preview
