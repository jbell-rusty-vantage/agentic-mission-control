"""Reopen the loop's selected revision and project the recorded history in iteration order."""

import json
from collections.abc import Awaitable, Callable
from typing import Any

from mission_control.domain.engine.canonical_json import hash_bytes
from mission_control.domain.engine.operator_contracts import OperatorFailure


async def loop_outputs(
    plan: dict[str, Any], get_blob: Callable[[str], Awaitable[bytes]]
) -> dict[str, Any]:
    values: dict[str, Any] = {}
    for name, ref in plan["loop_selection"].items():
        data = await get_blob(ref["hash"])
        if hash_bytes(data) != ref["hash"] or len(data) != ref["size"]:
            raise OperatorFailure("/loop_selection/" + name, "selected revision bytes disagree")
        value: Any
        if ref["form"] == "text":
            value = data.decode("utf-8")
        elif ref["form"] in {"collection", "structured"}:
            value = json.loads(data)
        else:
            value = data
        values[name] = value
        values["history." + name] = [
            {
                "iteration": row["iteration"],
                "source": row["exports"].get(name),
                "facts": row["facts"],
                "eligible": row["eligible"],
            }
            for row in plan["loop_history"]
        ]
    return values
