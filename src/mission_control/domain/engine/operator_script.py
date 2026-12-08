"""A bounded, deterministic projection script VM. It exposes only its JSON arguments."""

from __future__ import annotations

from typing import Any

from jsonpointer import JsonPointerException, resolve_pointer

from mission_control.domain.engine.canonical_json import hash_canonical, write_canonical
from mission_control.domain.engine.operator_contracts import OperatorFailure

IDENTITY = [{"op": "copy", "source": "/inputs/rows", "target": "rows"}, {"op": "return"}]


def run_script(
    program: list[dict[str, Any]],
    args: dict[str, Any],
    *,
    digest: str,
    max_steps: int,
    max_bytes: int,
) -> dict[str, Any]:
    if hash_canonical(program) != digest:
        raise OperatorFailure("/executable_hash", "script digest mismatch")
    result: dict[str, Any] = {}
    pc = 0
    for _ in range(max_steps):
        if not 0 <= pc < len(program):
            raise OperatorFailure("/program", "invalid instruction address")
        ins = program[pc]
        if ins == {"op": "return"}:
            return result
        if set(ins) == {"op", "source", "target"} and ins["op"] == "copy":
            try:
                result[ins["target"]] = resolve_pointer(args, ins["source"])
            except (JsonPointerException, TypeError) as error:
                raise OperatorFailure(f"/program/{pc}", "invalid source or target") from error
            if len(write_canonical(result)) > max_bytes:
                raise OperatorFailure("/result", "output limit")
            pc += 1
        elif set(ins) == {"op", "address"} and ins["op"] == "jump" and type(ins["address"]) is int:
            pc = ins["address"]
        else:
            raise OperatorFailure(f"/program/{pc}", "unknown instruction")
    raise OperatorFailure("/limits/max_steps", "script execution limit")
