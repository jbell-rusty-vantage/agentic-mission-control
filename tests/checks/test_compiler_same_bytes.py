"""Defect: a compile whose bytes depend on the process (hash seed, set order, the order in which
the registries were filled) gives two GraphIRs or two locks for the same manifest and world.

03, 18.6 (file 6 of 18.1; R-03-40, A8 step 5, A1 pass 12): F0 is compiled in three processes of
one build, each with its own hash seed, against the same seed catalog and Provider table fixture,
read and gathered by the compiler's table's own helpers (`write_seed`, `read_provider_table`,
`gather_world`). Each compiles in `draft` mode, then in `locked` mode with the lock that draft
returned. The first two fill the registries in 03's order; the third fills 03's registrations in
the reverse order, and registers two test checks of phase `compile` (each returning one warning)
in the reverse order too, so that only the order (owner, name) of pass 12 can make the bytes
agree. The test asserts that the three `CompileResult`s of `draft` are equal in canonical form
(A8: RFC 8785, a dataclass an object of its fields, a set a sorted list, bytes base64), that the
three locks have one hash, and that the three `GraphIR`s of `locked` are equal byte for byte and
have one `hash`.

Each process is this file run as a script (`child <order>`); it prints one JSON line.
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
TEST_CODES = ("TEST_SAME_BYTES_A", "TEST_SAME_BYTES_B")
# The two test checks and their codes, in the compiler's table's form of a test registration.
TEST_REGISTRATIONS: dict[str, Any] = {
    "codes": [
        {"code": code, "list": "warning", "kind": None, "retry_safe": None} for code in TEST_CODES
    ],
    "checks": [
        {
            "name": name,
            "owner": "test",
            "phase": "compile",
            "codes": [code],
            "returns": [{"code": code, "where": "", "what": f"The test check {name} warns."}],
        }
        for name, code in zip(("a_first", "b_second"), TEST_CODES, strict=True)
    ],
}
F0_CASE: dict[str, Any] = {"seed": "f0"}


def fill_registries(order: str) -> Any:
    """03's registries with the two test checks, in 03's order or with every registration
    reversed."""
    from tests.tables.compiler.test_compiler_table import register

    from mission_control.domain.engine.compiler import KindEntry, registries_of_03
    from mission_control.domain.engine.compiler.manifest_types import KINDS
    from mission_control.domain.engine.compiler.registry.agent_fragment import AGENT_FRAGMENT
    from mission_control.domain.engine.compiler.registry.codes import CODES_OF_03, OWNER
    from mission_control.domain.engine.compiler.registry.compiler_registries import (
        KIND_OWNERS,
        CompilerRegistries,
    )
    from mission_control.domain.engine.compiler.registry.standard_outputs import (
        AGENT_STANDARD_OUTPUTS,
    )

    if order == "03":
        registries = registries_of_03()
        register(registries, TEST_REGISTRATIONS, before_03=False)
        return registries
    registries = CompilerRegistries()
    for entry in reversed(CODES_OF_03):
        registries.register_code(entry)
    registries.register_standard_outputs("agent", OWNER, AGENT_STANDARD_OUTPUTS)
    registries.register_fragment(AGENT_FRAGMENT)
    for kind in reversed(KINDS):
        registries.register_kind_of_03(KindEntry(kind, KIND_OWNERS[kind], kind == "agent"))
    reversed_tests = {key: list(reversed(value)) for key, value in TEST_REGISTRATIONS.items()}
    register(registries, reversed_tests, before_03=False)
    return registries


def compile_in_child(order: str) -> None:
    from tests.tables.compiler.test_compiler_table import (
        FIXTURES,
        gather_world,
        read_provider_table,
        write_seed,
    )

    from mission_control.application.authoring.seed_catalog import SeedCatalog
    from mission_control.domain.engine.canonical_json import encode_value, write_canonical
    from mission_control.domain.engine.compiler import Compiler
    from mission_control.domain.engine.expressions import CelExpressionEvaluator

    document = (FIXTURES / "manifests" / "f0.yaml").read_bytes()
    table = read_provider_table(F0_CASE)
    compiler = Compiler(fill_registries(order), CelExpressionEvaluator())
    with tempfile.TemporaryDirectory() as tmp:
        catalog = SeedCatalog(write_seed(Path(tmp), F0_CASE))
        drafted = compiler.compile(
            document, gather_world(compiler, document, catalog, table), "draft"
        )
        out: dict[str, Any] = {
            "draft": base64.b64encode(write_canonical(encode_value(drafted))).decode("ascii"),
            "warnings": [w.code for w in drafted.warnings],
            "lock": None if drafted.lock is None else str(drafted.lock.hash),
        }
        if drafted.lock is not None:
            world = gather_world(compiler, document, catalog, table, drafted.lock)
            locked = compiler.compile(document, world, "locked")
            if locked.graph is not None:
                graph = write_canonical(encode_value(locked.graph))
                out["graph"] = base64.b64encode(graph).decode("ascii")
                out["graph_hash"] = str(locked.graph.hash)
    print(json.dumps(out))


def run_child(order: str, seed: str) -> dict[str, Any]:
    env = {**os.environ, "PYTHONHASHSEED": seed}
    done = subprocess.run(
        [sys.executable, "-X", "utf8", str(Path(__file__).resolve()), "child", order],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.strip().splitlines()[-1])


def test_the_same_manifest_lock_and_provider_table_give_the_same_bytes() -> None:
    first = run_child("03", "1")
    second = run_child("03", "2")
    third = run_child("reversed", "3")
    assert first["lock"] is not None, "F0 must pass in `draft` mode and return a lock"
    assert first["warnings"] == list(TEST_CODES), "pass 12 runs checks in the order (owner, name)"
    assert "graph" in first, "F0 must compile in `locked` mode to a GraphIR"
    for other in (second, third):
        assert other["draft"] == first["draft"]
        assert other["lock"] == first["lock"]
        assert other["graph"] == first["graph"]
        assert other["graph_hash"] == first["graph_hash"]


if __name__ == "__main__" and sys.argv[1:2] == ["child"]:
    sys.path[:0] = [str(ROOT / "src"), str(ROOT)]
    compile_in_child(sys.argv[2])
