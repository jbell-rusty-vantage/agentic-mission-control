"""Expose prior-round selections to plan sealing under each consuming unit's private name."""

from typing import Any, cast

from mission_control.domain.engine.canonical_json import Hash
from mission_control.domain.engine.compiler.compile_types import Address
from mission_control.domain.engine.scheduler.state import RunState
from mission_control.domain.engine.sealed_plan import InputRef, PlanSource


def carried_inputs(state: RunState) -> dict[str, InputRef]:
    values = {}
    for address in state.units:
        prefix, separator, after = address.rpartition("/iter:")
        if not separator:
            continue
        number, _, _ = after.partition("/")
        container = state.units.get(Address(prefix))
        if container is None or not container.expansion or not number.isdecimal():
            continue
        history = cast(list[dict[str, Any]], container.expansion.get("history") or [])
        prior = int(number) - 2
        if prior < 0 or prior >= len(history):
            continue
        for key, row in history[prior]["carry"].items():
            name = f"@carry:{address}:{key}"
            digest = Hash(row["hash"])
            selected = PlanSource(
                f"carry.{key}",
                Address(row["address"]),
                "accepted",
                row["output"],
                digest,
                row["size"],
                row["media_type"],
                None,
                row["revision_id"],
                row["revision"],
                row["attempt"],
            )
            values[name] = InputRef(name, digest, row["size"], row["media_type"], selected)
    return values
