"""Execute a pinned computation in a disposable child process with finite resource limits."""

from __future__ import annotations

import asyncio
import json
import sys
import tracemalloc
from typing import Any

from mission_control.adapters.compute_memory import restrict_working_memory
from mission_control.domain.catalog.operator_item import validate_operator_body
from mission_control.domain.engine.canonical_json import write_canonical
from mission_control.domain.engine.operator_contracts import OperatorFailure, check_schema
from mission_control.domain.engine.operator_script import run_script
from mission_control.domain.engine.operators import evaluate


def execute(
    item: dict[str, Any],
    inputs: dict[str, Any],
    params: dict[str, Any],
    schema: dict[str, Any] | None,
) -> dict[str, Any]:
    validate_operator_body(item)
    limit = item["limits"]["output_bytes"]
    if item["implementation"] == "script":
        check_schema(item["input_schema"], inputs, "/inputs")
        check_schema(item["params_schema"], params, "/params")
        script = item["script"]
        value = run_script(
            script["program"],
            {"inputs": inputs, "params": params},
            digest=script["executable_hash"],
            max_steps=script["max_steps"],
            max_bytes=limit,
        )
        check_schema(item["result_schema"], value, "/result")
        return value
    return evaluate(item["implementation"], inputs, params, schema=schema, output_limit=limit)


async def run_bounded(
    item: dict[str, Any],
    inputs: dict[str, Any],
    params: dict[str, Any],
    schema: dict[str, Any] | None,
) -> dict[str, Any]:
    data = write_canonical([item, inputs, params, schema])
    limits = item["limits"]
    if len(data) > limits["memory_bytes"]:
        raise OperatorFailure("/inputs", "working memory limit")
    child = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        __name__,
        str(limits["memory_bytes"]),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    assert child.stdout is not None
    try:
        # Startup time belongs to the worker, separately from the item's execution budget.
        async with asyncio.timeout(30):
            if await child.stdout.readline() != b"ready\n":
                raise RuntimeError("Compute executor failed during startup")
        async with asyncio.timeout(limits["time_ms"] / 1000):
            out, _ = await child.communicate(data)
    except TimeoutError as exc:
        raise OperatorFailure("/limits/time_ms", "execution timed out") from exc
    finally:
        if child.returncode is None:
            child.kill()
        await child.wait()
    if child.returncode:
        raise RuntimeError(f"Compute executor exited with code {child.returncode}")
    reply = json.loads(out)
    if "error" in reply:
        raise OperatorFailure(**reply["error"])
    value = reply["value"]
    if not isinstance(value, dict):
        raise RuntimeError("Compute executor returned an invalid result")
    return value


def main() -> None:
    startup_limit = int(sys.argv[1]) if len(sys.argv) > 1 else None
    if startup_limit is not None:
        restrict_working_memory(startup_limit)
    sys.stdout.buffer.write(b"ready\n")
    sys.stdout.buffer.flush()
    tracemalloc.start()
    try:
        item, inputs, params, schema = json.load(sys.stdin.buffer)
        if startup_limit is None:
            restrict_working_memory(item["limits"]["memory_bytes"])
        value = execute(item, inputs, params, schema)
        result = write_canonical({"value": value})
        _, peak = tracemalloc.get_traced_memory()
        if peak > item["limits"]["memory_bytes"]:
            raise OperatorFailure("/limits/memory_bytes", "working memory limit")
    except MemoryError:
        result = b'{"error":{"pointer":"/limits/memory_bytes","reason":"working memory limit"}}'
    except OperatorFailure as exc:
        result = write_canonical({"error": {"pointer": exc.pointer, "reason": exc.reason}})
    sys.stdout.buffer.write(result)


if __name__ == "__main__":
    main()
