"""Resolve manifest destinations against installation and catalog grants."""

from collections.abc import Mapping, Sequence
from typing import Any

from mission_control.domain.engine.compiler.compile_types import CompileWorld, GraphPublication


def target_name(target: Mapping[str, Any]) -> str:
    name = target.get("as")
    if target.get("to") == "application" and isinstance(name, str):
        return "application/" + name
    return "knowledge" if target.get("to") == "knowledge" else ""


def publications(fields: Mapping[str, object]) -> Sequence[tuple[dict[str, Any], dict[str, Any]]]:
    rows = fields.get("exports")
    return (
        [
            (row, target)
            for row in rows
            if isinstance(row, dict)
            and isinstance(row.get("name"), str)
            and isinstance(row.get("publish"), list)
            for target in row["publish"]
            if isinstance(target, dict)
        ]
        if isinstance(rows, list)
        else []
    )


def route(world: CompileWorld | None, name: str) -> dict[str, str]:
    found = world.lookups.get("transfer_contracts", {}).get(name) if world else None
    return found if isinstance(found, dict) else {}


def sealed_publication(
    world: CompileWorld | None, item: dict[str, Any], effect_hash: str
) -> GraphPublication:
    target = target_name(item)
    grant = route(world, target)
    return GraphPublication(
        target, grant["pin"], grant["effect"], effect_hash, item.get("claims"), "when" in item
    )
