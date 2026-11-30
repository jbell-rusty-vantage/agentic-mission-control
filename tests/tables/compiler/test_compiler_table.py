"""The one runner of the compiler's table of cases (03, 18.1 file 2; 18.3).

Each case is one file of `cases/`, named for what it earns. It names, in this order, what it expects
(`expect`), the mode, the manifest (a file of `fixtures/manifests/`, byte for byte as 03 prints it),
and the world: a seed directory of `fixtures/` with the item files the case adds or changes
(`seed_files`), the Provider table fixture with the rows the case adds (`provider_rows`), and for
`locked` and `compile_fragment` the lock: the lock a `draft` compile of `lock_of` returns, with an
entry for each ref of `lock_add`. A `compile_fragment` case names its host stage, a stage of a
`draft` compile of `host.manifest`.

The runner builds the world the way the World reader will (A9's loop over `Compiler.needs`, with
no retry: the seed catalog and the Provider table's files are read as they are), compiles, and
compares: `outcome`; the refusals, open items and warnings, each by the fields the case writes (a
case that writes `fingerprint` compares the refusal whole, `detail_ref` as the hash of the
refusal's detail by 5.9, since the compile in process leaves it none); and the lock's entries
where the case lists them. It never computes an expected value.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest
import yaml

from mission_control.application.authoring.seed_catalog import SeedCatalog
from mission_control.domain.engine.compiler import (
    CatalogSlice,
    Cell,
    Compiler,
    CompileResult,
    CompileWorld,
    Lock,
    LockEntry,
    PrincipalId,
    ProviderCells,
    ProviderTableSlice,
    Ref,
    TenantId,
    WorldRead,
    hash_bytes,
    hash_canonical,
    refusal_detail,
    registries_of_03,
    remedy_json,
)
from mission_control.domain.engine.expressions import CelExpressionEvaluator

HERE = Path(__file__).resolve().parent
CASES = HERE / "cases"
FIXTURES = HERE / "fixtures"
TENANT = TenantId("00000000-0000-0000-0000-000000000001")
OWNER = PrincipalId("00000000-0000-0000-0000-000000000002")
RELEASE = "dev"


def list_cases() -> list[Any]:
    return [pytest.param(path, id=path.stem) for path in sorted(CASES.glob("*.yaml"))]


def write_seed(tmp: Path, case: dict[str, Any]) -> Path:
    seed = tmp / "seed"
    shutil.copytree(FIXTURES / f"seed_{case.get('seed', 'f0')}", seed)
    for name, text in (case.get("seed_files") or {}).items():
        target = seed / name
        if text is None:
            target.unlink()
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(text.encode("utf-8"))
    return seed


def read_provider_table(case: dict[str, Any]) -> ProviderTableSlice:
    """The Provider table fixture, in the form of 06's files (06, 5.7), as 03's `Cell` reads it."""
    base = FIXTURES / "provider_table"
    texts = {"capabilities.yaml": (base / "capabilities.yaml").read_text(encoding="utf-8")}
    for file in sorted((base / "providers").glob("*.yaml")):
        texts[f"providers/{file.name}"] = file.read_text(encoding="utf-8")
    texts.update(case.get("provider_rows") or {})
    classes = {
        c["key"]: c["class"] for c in yaml.safe_load(texts["capabilities.yaml"])["capabilities"]
    }
    cells: dict[str, ProviderCells | None] = {}
    for name, text in sorted(texts.items()):
        if not name.startswith("providers/"):
            continue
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
    return ProviderTableSlice(str(hash_bytes(repr(sorted(texts.items())).encode())), cells)


def gather_world(
    compiler: Compiler,
    document: bytes,
    catalog: SeedCatalog,
    table: ProviderTableSlice,
    lock: Lock | None = None,
    host: Any = None,
) -> CompileWorld:
    """A9's loop over `needs`: read what the document asks for until it asks for nothing."""
    asked: list[Ref] = []
    every = catalog.read_now([])
    exact_items = {
        item.ref: item for item in catalog.read_now(list(_all_refs(catalog))).items.values()
    }
    known: set[str] = set()
    slice_ = CatalogSlice(every.generation, {}, {})
    world = _world(slice_, table, lock, exact_items, frozenset(), known)
    for _ in range(9):
        missing = compiler.needs(document, world, host)
        if not missing:
            return world
        for need in missing:
            if need.kind == "catalog_item" and need.ref is not None:
                asked.append(Ref(need.ref))
            elif need.kind == "provider" and need.ref is not None:
                known.add(need.ref)
        read = catalog.read_now(asked)
        world = _world(read, table, lock, exact_items, frozenset(asked), known)
    raise AssertionError("needs still asks for something after eight reads")


def _all_refs(catalog: SeedCatalog) -> list[Ref]:
    return [
        Ref(f"{p.parent.name}:{p.stem.split('@')[0]}@{p.stem.split('@')[1]}")
        for p in catalog.directory.rglob("*.yaml")
    ]


def _world(
    read: CatalogSlice,
    table: ProviderTableSlice,
    lock: Lock | None,
    exact_items: dict[Ref, Any],
    asked: frozenset[Ref],
    known: set[str],
) -> CompileWorld:
    cells = {name: table.cells.get(name) for name in known}
    provider_table = ProviderTableSlice(table.version, cells)
    items = {item.hash: item for item in exact_items.values()} if lock is not None else {}
    return CompileWorld(
        tenant=TENANT,
        owner=OWNER,
        release=RELEASE,
        catalog=None if lock is not None else read,
        lock=lock,
        current=None,
        items=items,
        asked=asked if lock is not None else frozenset(),
        provider_table=provider_table,
        lookups={},
        read_at=WorldRead(RELEASE, read.generation, table.version),
    )


def compile_case(case: dict[str, Any], tmp: Path) -> CompileResult:
    registries = registries_of_03()
    compiler = Compiler(registries, CelExpressionEvaluator())
    catalog = SeedCatalog(write_seed(tmp, case))
    table = read_provider_table(case)
    document = (FIXTURES / "manifests" / case["manifest"]).read_bytes()
    mode = case["mode"]
    if mode == "draft":
        return compiler.compile(document, gather_world(compiler, document, catalog, table), "draft")
    lock_source = (FIXTURES / "manifests" / case["lock_of"]).read_bytes()
    drafted = compiler.compile(
        lock_source, gather_world(compiler, lock_source, catalog, table), "draft"
    )
    assert drafted.lock is not None, "the manifest the lock is made from must pass"
    entries = dict(drafted.lock.entries)
    added = catalog.read_now([Ref(r) for r in case.get("lock_add", [])])
    for written, exact in added.resolved.items():
        assert exact is not None
        entries[written] = LockEntry(written, exact, added.items[exact].hash)
    lock = Lock(hash_canonical(entries), entries)
    if mode == "locked":
        world = gather_world(compiler, document, catalog, table, lock)
        return compiler.compile(document, world, "locked")
    host_case = case["host"]
    assert drafted.resolved is not None
    host = drafted.resolved.stages[host_case["stage"]]
    world = gather_world(compiler, document, catalog, table, lock, host)
    return compiler.compile_fragment(document, host, world)


def as_seen(finding: Any) -> dict[str, Any]:
    seen: dict[str, Any] = {"code": finding.code, "where": finding.where}
    if hasattr(finding, "reason"):
        seen["reason"] = finding.reason
    for name in ("what", "why", "retry_safe", "see", "kind", "fingerprint"):
        if hasattr(finding, name):
            seen[name] = getattr(finding, name)
    seen["remedy"] = remedy_json(finding.remedy)
    if hasattr(finding, "fingerprint"):
        seen["detail_ref"] = str(hash_bytes(refusal_detail(finding)))
    return seen


def compare(expected: list[dict[str, Any]], found: list[Any]) -> None:
    seen = [as_seen(f) for f in found]
    assert len(seen) == len(expected), f"expected {len(expected)} findings, found {seen}"
    for want, got in zip(expected, seen, strict=True):
        want = dict(want)
        if "edit" in want:
            want.setdefault("remedy", {})
            want["remedy"] = {**got["remedy"], "edit": want.pop("edit")}
        if "remedy" in want and "text" not in want["remedy"]:
            want["remedy"] = {**got["remedy"], **want["remedy"]}
        picked = {k: got.get(k) for k in want}
        assert picked == want


@pytest.mark.parametrize("path", list_cases())
def test_case(path: Path, tmp_path: Path) -> None:
    case = yaml.safe_load(path.read_text(encoding="utf-8"))
    expect = case["expect"]
    result = compile_case(case, tmp_path)
    outcome = "refused" if result.refusals else "open" if result.open_items else "passed"
    assert outcome == expect["outcome"], [as_seen(r) for r in result.refusals]
    compare(expect.get("refusals", []), list(result.refusals))
    compare(expect.get("open_items", []), list(result.open_items))
    compare(expect.get("warnings", []), list(result.warnings))
    if "lock" in expect:
        assert result.lock is not None
        got = {str(w): str(e.exact) for w, e in result.lock.entries.items()}
        assert got == expect["lock"]
    if "graph" in expect:
        assert result.graph is not None
        assert list(result.graph.order) == expect["graph"]["order"]
        assert len(result.transfer_table) == expect["graph"]["transfer_rows"]
