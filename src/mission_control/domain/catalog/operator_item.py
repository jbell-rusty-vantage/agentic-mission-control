"""Validate immutable operator definitions and describe the installed built-in implementation."""

from __future__ import annotations

from functools import cache
from importlib.resources import files
from io import StringIO
from tokenize import COMMENT, generate_tokens
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

from mission_control.domain.engine.canonical_json import hash_bytes, hash_canonical
from mission_control.domain.engine.operator_contracts import CONTRACTS, OperatorFailure
from mission_control.domain.engine.operator_script import IDENTITY

LIMITS = {"time_ms": 5000, "memory_bytes": 67108864, "output_bytes": 1048576}


def executable_source(raw: bytes) -> bytes:
    """Canonical Python source for a pin, independent of newlines and PEP 484 type comments."""
    raw = raw.replace(b"\r\n", b"\n")
    if b"# type:" not in raw:
        return raw
    source = raw.decode("utf-8")
    lines = source.splitlines(keepends=True)
    for token in generate_tokens(StringIO(source).readline):
        if token.type == COMMENT and token.string.startswith("# type:"):
            row, column = token.start
            original = lines[row - 1]
            newline = "\n" if original.endswith("\n") else ""
            lines[row - 1] = original[:column].rstrip(" \t") + newline
    return "".join(lines).encode("utf-8")


@cache
def implementation_hash(name: str) -> str:
    # Include the VM and shared executable code in the pin.
    package = files("mission_control.domain.engine")
    modules = ("operators.py", "operator_contracts.py", "operator_script.py")
    sources = [hash_bytes(executable_source((package / n).read_bytes())) for n in modules]
    return hash_canonical(["builtin", name, sources])


def operator_item(name: str) -> dict[str, Any]:
    inputs, params, outputs = CONTRACTS[name]
    body = {
        "implementation": name,
        "implementation_hash": implementation_hash(name),
        "input_schema": inputs,
        "params_schema": params,
        "result_schema": outputs,
        "limits": LIMITS,
    }
    if name == "script":
        body["script"] = {
            "entrypoint": "projection-v1",
            "program": IDENTITY,
            "executable_hash": hash_canonical(IDENTITY),
            "max_steps": 1024,
        }
    return {"ref": f"operator:{name}@1", "runnable": True, "body": body}


def _require_local_schema(value: Any, pointer: str) -> None:
    if isinstance(value, list):
        for i, child in enumerate(value):
            _require_local_schema(child, f"{pointer}/{i}")
    elif isinstance(value, dict):
        for field, child in value.items():
            if (
                field in {"$ref", "$dynamicRef", "$recursiveRef"}
                and isinstance(child, str)
                and not child.startswith("#")
            ):
                raise OperatorFailure(
                    f"{pointer}/{field}", "external schema references are not sealed"
                )
            _require_local_schema(child, f"{pointer}/{field}")


def validate_operator_body(body: dict[str, Any]) -> None:
    name = body.get("implementation")
    if not isinstance(name, str) or name not in CONTRACTS:
        raise OperatorFailure("/implementation", "unserved implementation")
    keys = {
        "implementation",
        "implementation_hash",
        "input_schema",
        "params_schema",
        "result_schema",
        "limits",
    }
    if name == "script":
        keys.add("script")
    if set(body) != keys:
        raise OperatorFailure("/", "incorrect operator definition fields")
    if body["implementation_hash"] != implementation_hash(name):
        raise OperatorFailure("/implementation_hash", "implementation pin mismatch")
    limits = body["limits"]
    if not isinstance(limits, dict) or set(limits) != set(LIMITS):
        raise OperatorFailure("/limits", "expected finite time, memory and output ceilings")
    for field, ceiling in LIMITS.items():
        if type(limits[field]) is not int or not 0 < limits[field] <= ceiling:
            raise OperatorFailure("/limits/" + field, "exceeds implementation bounds")
    for key, contract in zip(
        ("input_schema", "params_schema", "result_schema"), CONTRACTS[name], strict=True
    ):
        if not isinstance(body[key], dict):
            raise OperatorFailure("/" + key, "schema required")
        if name != "script" and body[key] != contract:
            raise OperatorFailure("/" + key, "builtin contract mismatch")
        try:
            _require_local_schema(body[key], "/" + key)
            Draft202012Validator.check_schema(body[key])
        except SchemaError as exc:
            raise OperatorFailure("/" + key, exc.message) from exc
    if name == "script":
        script = body["script"]
        if not isinstance(script, dict) or set(script) != {
            "entrypoint",
            "program",
            "executable_hash",
            "max_steps",
        }:
            raise OperatorFailure("/script", "missing script pin or limits")
        if script["entrypoint"] != "projection-v1" or not isinstance(script["program"], list):
            raise OperatorFailure("/script", "unserved script VM")
        if (
            not all(isinstance(i, dict) for i in script["program"])
            or hash_canonical(script["program"]) != script["executable_hash"]
        ):
            raise OperatorFailure("/script/executable_hash", "script digest mismatch")
        if type(script["max_steps"]) is not int or not 0 < script["max_steps"] <= 65536:
            raise OperatorFailure("/script/max_steps", "finite instruction budget required")
