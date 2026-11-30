"""Defect: a compile whose bytes depend on the process (hash seed, set order, the order in which
the registries were filled) gives two GraphIRs or two locks for the same manifest and world.

03, 18.6 (file 6 of 18.1; R-03-40, A8 step 5, A1 pass 12): F0 is compiled in three processes of
one build, each with its own hash seed, against the same seed catalog and Provider table fixture
(the compiler's table's `fixtures/`). Each compiles in `draft` mode, then in `locked` mode with
the lock that draft returned. The first two fill the registries in 03's order; the third fills
them in the reverse order, and registers two test checks of phase `compile` (each returning one
warning) in the reverse order too, so that only the order (owner, name) of pass 12 can make the
bytes agree. The test asserts that the three `CompileResult`s of `draft` are equal in canonical
form (A8: RFC 8785, a dataclass an object of its fields, a set a sorted list, bytes base64), that
the three locks have one hash, and that the three `GraphIR`s of `locked` are equal byte for byte
and have one `hash`.

Each process is this file run as a script (`child <order>`); it prints one JSON line.
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "tables" / "compiler" / "fixtures"
TENANT = "00000000-0000-0000-0000-000000000001"
OWNER = "00000000-0000-0000-0000-000000000002"
RELEASE = "dev"
TEST_CODES = ("TEST_SAME_BYTES_A", "TEST_SAME_BYTES_B")


# --- the child ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class WarningCheck:
    """A test check of phase `compile` that returns one warning of its own code."""

    name: str
    code: str
    owner: str = "test"
    phase: str = "compile"

    @property
    def codes(self) -> tuple[str, ...]:
        return (self.code,)

    def lookup_keys(self, document: Any, world: Any) -> tuple[str, ...]:
        return ()

    def run(self, graph: Any, world: Any) -> tuple[Any, ...]:
        from mission_control.domain.engine.compiler import DraftFinding, JsonPointer, Remedy

        what = f"The test check {self.name} warns."
        return (DraftFinding(self.code, None, JsonPointer(""), what, "", Remedy("Nothing to do.")),)


def fill_registries(order: str) -> Any:
    """03's registries, with the two test checks and their codes, in 03's order or reversed."""
    from mission_control.domain.engine.compiler import CodeEntry, CompilerRegistries, KindEntry
    from mission_control.domain.engine.compiler.manifest_types import KINDS
    from mission_control.domain.engine.compiler.registry.agent_fragment import AGENT_FRAGMENT
    from mission_control.domain.engine.compiler.registry.codes import CODES_OF_03, OWNER
    from mission_control.domain.engine.compiler.registry.registries import (
        KIND_OWNERS,
        registries_of_03,
    )
    from mission_control.domain.engine.compiler.registry.standard_outputs import (
        AGENT_STANDARD_OUTPUTS,
    )

    codes = [
        CodeEntry(code, "warning", "test", (), None, None, "A test warning.", "Nothing.")
        for code in TEST_CODES
    ]
    checks = [WarningCheck("a_first", TEST_CODES[0]), WarningCheck("b_second", TEST_CODES[1])]
    if order == "03":
        registries = registries_of_03()
    else:
        registries = CompilerRegistries()
        for entry in reversed(CODES_OF_03):
            registries.register_code(entry)
        registries.register_standard_outputs("agent", OWNER, AGENT_STANDARD_OUTPUTS)
        registries.register_fragment(AGENT_FRAGMENT)
        for kind in reversed(KINDS):
            registries.register_kind_of_03(KindEntry(kind, KIND_OWNERS[kind], kind == "agent"))
        codes.reverse()
        checks.reverse()
    for code in codes:
        registries.register_code(code)
    for check in checks:
        registries.register_check(check)
    return registries


def provider_table() -> Any:
    """The Provider table fixture, in the form of 06's files, as 03's `Cell` reads it."""
    import yaml

    from mission_control.domain.engine.compiler import (
        Cell,
        ProviderCells,
        ProviderTableSlice,
        Ref,
        hash_bytes,
    )

    base = FIXTURES / "provider_table"
    capabilities = yaml.safe_load((base / "capabilities.yaml").read_text(encoding="utf-8"))
    classes = {c["key"]: c["class"] for c in capabilities["capabilities"]}
    cells: dict[str, Any] = {}
    texts = []
    for file in sorted((base / "providers").glob("*.yaml")):
        text = file.read_text(encoding="utf-8")
        texts.append(text)
        row = yaml.safe_load(text)
        pin = str(row["pin"])
        cells[row["provider"]] = ProviderCells(
            Ref(f"{row['provider']}@{pin}"),
            pin,
            {
                key: Cell(
                    key,
                    value["level"],
                    value["proof_state"],
                    classes.get(key, "guarantee") == "guarantee",
                    value.get("enforcement"),
                    value["stability"],
                    value.get("limit"),
                )
                for key, value in row["cells"].items()
            },
        )
    return ProviderTableSlice(str(hash_bytes("".join(texts).encode("utf-8"))), cells)


def gather_world(compiler: Any, document: bytes, catalog: Any, table: Any, lock: Any) -> Any:
    """A9's loop over `needs`: read what the document asks for until it asks for nothing."""
    from mission_control.domain.engine.compiler import (
        CompileWorld,
        PrincipalId,
        ProviderTableSlice,
        Ref,
        TenantId,
        WorldRead,
    )

    every = [
        Ref(f"{p.parent.name}:{p.stem.partition('@')[0]}@{p.stem.partition('@')[2]}")
        for p in sorted(catalog.directory.rglob("*.yaml"))
    ]
    exact_items = catalog.read_now(every).items
    asked: list[Any] = []
    known: set[str] = set()

    def world() -> Any:
        read = catalog.read_now(asked)
        cells = {name: table.cells.get(name) for name in sorted(known)}
        return CompileWorld(
            tenant=TenantId(TENANT),
            owner=PrincipalId(OWNER),
            release=RELEASE,
            catalog=None if lock is not None else read,
            lock=lock,
            current=None,
            items={item.hash: item for item in exact_items.values()} if lock is not None else {},
            asked=frozenset(asked) if lock is not None else frozenset(),
            provider_table=ProviderTableSlice(table.version, cells),
            lookups={},
            read_at=WorldRead(RELEASE, read.generation, table.version),
        )

    current = world()
    for _ in range(9):
        missing = compiler.needs(document, current, None)
        if not missing:
            return current
        for need in missing:
            if need.kind == "catalog_item" and need.ref is not None:
                asked.append(Ref(need.ref))
            elif need.kind == "provider" and need.ref is not None:
                known.add(need.ref)
        current = world()
    raise RuntimeError("needs still asks for something after eight reads")


def child(order: str) -> None:
    from mission_control.application.authoring.seed_catalog import SeedCatalog
    from mission_control.domain.engine.compiler import (
        Compiler,
        canonical_bytes,
        to_json_value,
    )
    from mission_control.domain.engine.expressions import CelExpressionEvaluator

    document = (FIXTURES / "manifests" / "f0.yaml").read_bytes()
    catalog = SeedCatalog(FIXTURES / "seed_f0")
    table = provider_table()
    compiler = Compiler(fill_registries(order), CelExpressionEvaluator())
    drafted = compiler.compile(
        document, gather_world(compiler, document, catalog, table, None), "draft"
    )
    out: dict[str, Any] = {
        "draft": base64.b64encode(canonical_bytes(to_json_value(drafted))).decode("ascii"),
        "warnings": [w.code for w in drafted.warnings],
        "lock": None if drafted.lock is None else str(drafted.lock.hash),
    }
    if drafted.lock is not None:
        world = gather_world(compiler, document, catalog, table, drafted.lock)
        locked = compiler.compile(document, world, "locked")
        if locked.graph is not None:
            out["graph"] = base64.b64encode(canonical_bytes(to_json_value(locked.graph))).decode()
            out["graph_hash"] = str(locked.graph.hash)
    print(json.dumps(out))


# --- the test ----------------------------------------------------------------------------------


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
    sys.path.insert(0, str(ROOT / "src"))
    child(sys.argv[2])
