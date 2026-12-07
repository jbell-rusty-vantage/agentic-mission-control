"""Defect: a compile whose bytes depend on the process (hash seed, set order, the order in which
the registries were filled) gives two GraphIRs or two locks for the same manifest and world.

03, 18.6 (file 6 of 18.1; R-03-40, A8 step 5, A1 pass 12): F0 is compiled in three processes of
one build, each with its own hash seed, against the same seed catalog and Provider table fixture,
read and gathered by the compiler's table's own helpers (`write_seed`, `read_provider_table`,
`gather_world`). Each compiles in `draft` mode, then in `locked` mode with the lock that draft
returned. The first two fill the registries in 03's order, an owner's registrations after
03's; the third registers the owner's first, each list reversed, then 03's in the reverse order.
The owner registers two test checks of phase `compile`, each returning one warning (one also lists
03's `ENVIRONMENT_WIDENED`), and a fragment at the place `environment` with an authority setting,
`test_authority`, which F0 does not write: its name joins the reasons of `ENVIRONMENT_WIDENED`
and `PLANNER_GRAPH_TOO_WIDE` whichever side registers first, and each process prints the
registry of codes in canonical form, which must be the same three times. The two checks' owners
sort the other way from their names, so only
the order (owner, name) of pass 12, not the name alone, gives the warnings in the order asserted.
The seeds of the first two processes, 15 and 30, are chosen so that every two-element sequence F0
holds is ordered both ways between them: by `hash` and by the iteration of a two-element set, the
two stages (by key and by pointer), the two transfer rows' sources, the two bindings and the two
declared outputs come one way under seed 15 and the other under seed 30 (shown on this build's
Python 3.12 by running `hash` and a set of each pair under seeds 0 to 40, the probe kept with the
build's ledger; 15 and 30 are the first pair opposite on all of them). A product that orders any of
them by hash or by a set gives the two processes different bytes. The test asserts that the
three `CompileResult`s of `draft` are equal in canonical form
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
# The checks by name, with owners that sort the other way: pass 12's order (owner, name) runs
# `b_second` (owner `test_a`) before `a_first` (owner `test_b`).
TEST_CHECKS = (("a_first", "test_b", TEST_CODES[0]), ("b_second", "test_a", TEST_CODES[1]))
SEEDS = ("15", "30", "3")  # 15 and 30 order every two-element sequence of F0 both ways
WIDENING = ("ENVIRONMENT_WIDENED", "PLANNER_GRAPH_TOO_WIDE")  # their reasons are the settings'
# The owner's registrations, in the compiler's table's form of a test registration: two test
# checks and their codes, and a fragment with an authority setting.
TEST_REGISTRATIONS: dict[str, Any] = {
    "codes": [
        {"code": code, "list": "warning", "kind": None, "retry_safe": None} for code in TEST_CODES
    ],
    "checks": [
        {
            "name": name,
            "owner": owner,
            "phase": "compile",
            "codes": [code, *(["ENVIRONMENT_WIDENED"] if name == "b_second" else [])],
            "returns": [{"code": code, "where": "", "what": f"The test check {name} warns."}],
        }
        for name, owner, code in TEST_CHECKS
    ],
    "fragments": [
        {
            "owner": "test",
            "applies_to": "environment",
            "document": {
                "type": "object",
                "properties": {"test_authority": {"type": "array", "items": {"type": "string"}}},
            },
            "settings": [
                {
                    "name": "test_authority",
                    "pointer": "test_authority",
                    "rule": "authority",
                    "narrows": "subset",
                }
            ],
        }
    ],
}
F0_CASE: dict[str, Any] = {"seed": "f0"}


def fill_registries(order: str) -> Any:
    """03's registries with the owner's test registrations: in 03's order, the owner's after; or
    the owner's first, then 03's, every list reversed."""
    from tests.tables.compiler.test_compiler_table import register

    from mission_control.domain.agents.agent_fragments import fragments
    from mission_control.domain.engine.compiler import KindEntry, registries_of_03
    from mission_control.domain.engine.compiler.manifest_types import KINDS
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
        for fragment in fragments():
            registries.register_fragment(fragment)
        register(registries, TEST_REGISTRATIONS, before_03=False)
        return registries
    registries = CompilerRegistries()
    reversed_tests = {key: list(reversed(value)) for key, value in TEST_REGISTRATIONS.items()}
    register(registries, reversed_tests, before_03=False)
    for entry in reversed(CODES_OF_03):
        registries.register_code(entry)
    registries.register_standard_outputs("agent", OWNER, AGENT_STANDARD_OUTPUTS)
    for fragment in reversed(fragments()):
        registries.register_fragment(fragment)
    for kind in reversed(KINDS):
        registries.register_kind_of_03(KindEntry(kind, KIND_OWNERS[kind], kind == "agent"))
    return registries


def compile_in_child(order: str) -> None:
    from tests.tables.compiler.file_catalog import SeedCatalog
    from tests.tables.compiler.test_compiler_table import (
        FIXTURES,
        gather_world,
        read_provider_table,
        write_seed,
    )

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
    codes = tuple(compiler.registries.codes())
    out["codes"] = base64.b64encode(write_canonical(encode_value(codes))).decode("ascii")
    out["widening"] = {e.code: list(e.reasons) for e in codes if e.code in WIDENING}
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
    first = run_child("03", SEEDS[0])
    second = run_child("03", SEEDS[1])
    third = run_child("reversed", SEEDS[2])
    assert first["lock"] is not None, "F0 must pass in `draft` mode and return a lock"
    assert first["warnings"] == [TEST_CODES[1], TEST_CODES[0]], "pass 12: the order (owner, name)"
    assert "graph" in first, "F0 must compile in `locked` mode to a GraphIR"
    for code in WIDENING:
        assert "test_authority" in first["widening"][code], first["widening"]
    for other in (second, third):
        assert other["draft"] == first["draft"]
        assert other["lock"] == first["lock"]
        assert other["graph"] == first["graph"]
        assert other["graph_hash"] == first["graph_hash"]
        assert other["codes"] == first["codes"]


if __name__ == "__main__" and sys.argv[1:2] == ["child"]:
    sys.path[:0] = [str(ROOT / "src"), str(ROOT)]
    compile_in_child(sys.argv[2])
