"""The one runner of the compiler's table of cases (03, 18.1 file 2; 18.3).

Each case is one file of `cases/`, named for what it earns. It holds, in this order, what it expects
(`expect`), the mode, the document and the world. The runner never computes an expected value.

The mode (`mode`): `draft`, `locked`, `compile_fragment`, `validate` or `fit`.

The document, one of:
- `manifest`: a file of `fixtures/manifests/`, byte for byte (the examples of 5.10, F0, F1);
- `base` (`f0.yaml` or another file there), changed by `text_edits` (each `{old, new}`, `old`
  occurring exactly once, applied in order to the text: for what only text can say, an anchor, a
  tag, a key written twice, a padding) and then by `patch` (RFC 6902 operations `{op, path,
  value}` whose `path` is a manifest pointer, applied with `apply_edit` to the parsed document,
  which is then written again as YAML);
- `manifest_text`: the document's text.

The world:
- `seed` (`f0` or `f1`) with `seed_files` (a path under the seed directory to an item file's
  text, or null to remove the file);
- `provider_rows`: files of the Provider table fixture (`providers/<id>.yaml`) to add or replace,
  or null to remove;
- `lock_of` (a file of `fixtures/manifests/`) for `locked`, `compile_fragment` and `fit`: the lock
  a `draft` compile of it returns, with an entry for each ref of `lock_add` and none for each ref
  of `lock_remove`;
- `host: {stage}`: for `compile_fragment`, the host, a stage of that `draft` compile;
- `registrations`: test registrations made in the test registries before the first call (03, 18.3,
  "(fragment: NN)"): `kinds` (`{kind, owner, has_runtime, before_03}`), `fragments`,
  `checks` and `codes`, `standard_outputs` (`{kind, owner, outputs}`); see `build_fragment` and
  `build_check` for their keys. `late_registrations`, of the same form, are made after a first
  compile of the document.
- `forecast`: a forecast, as data, given to `check_forecast` after a `draft` compile whose result
  has a resolved graph; its findings join the compile's, as the draft check joins them.
- `fit_stage`: for `fit`, the manifest pointer of the stage judged on every provider of the table.

What it expects (`expect`):
- `outcome` (`passed`, `refused`, `open`), and `refusals`, `open_items` and `warnings`, each a list
  compared in order by the fields each entry writes (`edit` is the remedy's edit). An entry that
  writes `fingerprint` is compared whole, `detail_ref` as the hash of the refusal's detail by 5.9.
  For each refusal or open item whose edit is not null, the runner applies the edit with
  `apply_edit`, compiles again and asserts that the finding is gone (R-03-52); `recompile: false`
  on the entry skips that;
- `not_checked`: for `validate`, a list of texts, each found in one line of `not_checked`;
- `lock` (each ref as written to its exact ref), `graph` (`order`, `transfer_rows`), `effective`
  (`{stage, setting, value, set_by, dropped}`, `stage` an address, or `workflow`);
- `fit_lines`: for `fit`, by provider ref, `{refusals, warnings}` compared as above;
- `raises`: the name of the exception the compile, or a registration, raises (a defect).
"""

from __future__ import annotations

import shutil
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import pytest
import yaml

from mission_control.application.authoring.seed_catalog import SeedCatalog
from mission_control.domain.engine.compiler import (
    Address,
    CatalogSlice,
    Cell,
    CodeEntry,
    Compiler,
    CompileResult,
    CompilerRegistries,
    CompileWorld,
    DraftFinding,
    Edit,
    JsonPointer,
    KindEntry,
    Lock,
    LockEntry,
    PrincipalId,
    ProviderCells,
    ProviderTableSlice,
    Ref,
    Remedy,
    ResolvedOutputContract,
    Schema,
    TenantId,
    WorldRead,
    apply_edit,
    hash_bytes,
    hash_canonical,
    refusal_detail,
    registries_of_03,
    remedy_json,
)
from mission_control.domain.engine.compiler.canonical_json import (
    canonical_bytes,
    from_json_value,
    to_json_value,
)
from mission_control.domain.engine.compiler.compile_types import (
    FragmentExpression,
    FragmentReference,
)
from mission_control.domain.engine.compiler.manifest_parse import to_stage
from mission_control.domain.engine.compiler.manifest_types import DeclaredFact, Group, Quorum
from mission_control.domain.engine.compiler.names_and_lock import item_of
from mission_control.domain.engine.expressions import CelExpressionEvaluator

HERE = Path(__file__).resolve().parent
CASES = HERE / "cases"
FIXTURES = HERE / "fixtures"
TENANT = TenantId("00000000-0000-0000-0000-000000000001")
OWNER = PrincipalId("00000000-0000-0000-0000-000000000002")
RELEASE = "dev"


def list_cases() -> list[Any]:
    return [pytest.param(path, id=path.stem) for path in sorted(CASES.glob("*.yaml"))]


# --- the document --------------------------------------------------------------------------------


def dump(document: Mapping[str, Any]) -> bytes:
    return yaml.safe_dump(dict(document), sort_keys=False, allow_unicode=True).encode("utf-8")


def read_document(case: Mapping[str, Any]) -> bytes:
    if "manifest_text" in case:
        data = str(case["manifest_text"]).encode("utf-8")
    elif "manifest" in case:
        data = (FIXTURES / "manifests" / case["manifest"]).read_bytes()
    else:
        data = edited(case["base"], case.get("text_edits"), case.get("patch"))
    return pad(data, case.get("pad_to"))


def edited(base: str, text_edits: Any, patch: Any) -> bytes:
    """A file of `fixtures/manifests/`, with its text edits, then its patch."""
    text = (FIXTURES / "manifests" / base).read_text(encoding="utf-8")
    for edit in text_edits or ():
        assert text.count(edit["old"]) == 1, f"`{edit['old']}` does not occur exactly once"
        text = text.replace(edit["old"], edit["new"])
    if not patch:
        return text.encode("utf-8")
    document: Mapping[str, Any] = yaml.safe_load(text)
    for op in patch:
        document = apply_edit(document, Edit(op["op"], JsonPointer(op["path"]), op.get("value")))
    return dump(document)


def pad(data: bytes, size: int | None) -> bytes:
    """The document padded with a comment line to exactly `size` bytes (`pad_to`)."""
    if size is None:
        return data
    room = size - len(data) - 2
    assert room >= 0, "the document is already larger than `pad_to`"
    return data + b"#" + b" " * room + b"\n"


# --- the world -----------------------------------------------------------------------------------


def write_seed(tmp: Path, case: Mapping[str, Any]) -> Path:
    seed = tmp / "seed"
    shutil.copytree(FIXTURES / f"seed_{case.get('seed', 'f0')}", seed)
    for name, text in (case.get("seed_files") or {}).items():
        target = seed / name
        if text is None:
            target.unlink()
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(str(text).encode("utf-8"))
    return seed


def read_provider_table(case: Mapping[str, Any]) -> ProviderTableSlice:
    """The Provider table fixture, in the form of 06's files (06, 5.7), as 03's `Cell` reads it."""
    base = FIXTURES / "provider_table"
    texts: dict[str, str | None] = {
        "capabilities.yaml": (base / "capabilities.yaml").read_text(encoding="utf-8")
    }
    for file in sorted((base / "providers").glob("*.yaml")):
        texts[f"providers/{file.name}"] = file.read_text(encoding="utf-8")
    texts.update(case.get("provider_rows") or {})
    capabilities = yaml.safe_load(texts["capabilities.yaml"] or "")["capabilities"]
    classes = {c["key"]: c["class"] for c in capabilities}
    # A row holds one cell for every capability (06, 5.7); one the fixture leaves out is `absent`.
    absent = {"level": "absent", "proof_state": "not_read", "stability": "ga"}
    cells: dict[str, ProviderCells | None] = {}
    for name, text in sorted(texts.items()):
        if not name.startswith("providers/") or text is None:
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
                for key, value in {**dict.fromkeys(classes, absent), **row["cells"]}.items()
            },
        )
    version = hash_bytes(repr(sorted((k, v or "") for k, v in texts.items())).encode())
    return ProviderTableSlice(str(version), cells)


def gather_world(
    compiler: Compiler,
    document: bytes,
    catalog: SeedCatalog,
    table: ProviderTableSlice,
    lock: Lock | None = None,
    host: Any = None,
    providers: str = "named",
) -> CompileWorld:
    """A9's loop over `needs`: read what the document asks for until it asks for nothing; with
    `providers="all"`, every provider's cells and its catalog item at its pin too."""
    asked: list[Ref] = []
    exact_items = {item.ref: item for item in catalog.read_now(_all_refs(catalog)).items.values()}
    known: set[str] = set()
    if providers == "all":
        known = set(table.cells)
        asked += [row.provider for row in table.cells.values() if row is not None]
    world = _world(catalog.read_now(asked), table, lock, exact_items, frozenset(asked), known)
    for _ in range(9):
        missing = compiler.needs(document, world, host)
        if not missing:
            return world
        for need in missing:
            if need.kind == "catalog_item" and need.ref is not None:
                asked.append(Ref(need.ref))
            elif need.kind == "provider" and need.ref is not None:
                known.add(need.ref)
        world = _world(catalog.read_now(asked), table, lock, exact_items, frozenset(asked), known)
    raise AssertionError("needs still asks for something after eight reads")


def _all_refs(catalog: SeedCatalog) -> list[Ref]:
    refs = []
    for path in catalog.directory.rglob("*.yaml"):
        name, _, version = path.stem.partition("@")
        refs.append(Ref(f"{path.parent.name}:{name}@{version}"))
    return refs


def _world(
    read: CatalogSlice,
    table: ProviderTableSlice,
    lock: Lock | None,
    exact_items: Mapping[Ref, Any],
    asked: frozenset[Ref],
    known: set[str],
) -> CompileWorld:
    cells = {name: table.cells.get(name) for name in known}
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
        provider_table=ProviderTableSlice(table.version, cells),
        lookups={},
        read_at=WorldRead(RELEASE, read.generation, table.version),
    )


# --- test registrations (03, 18.3: data for the real registry, never a double of it) --------------


@dataclass(frozen=True)
class CaseSetting:
    """A setting a test fragment declares: `narrows` is `subset` (a nearer set is inside the
    inherited one), `superset`, or `asks` (a nearer policy holds every inherited ask); a `list`
    setting merges lists, and a nearer item written `-<name>` drops that named item."""

    name: str
    pointer: str
    rule: Any
    narrowing: str = "subset"
    default: object | None = None

    def bottom(self, world: CompileWorld | None) -> object | None:
        return self.default

    def narrows(self, nearer: object, inherited: object) -> bool:
        mine, theirs = _as_set(nearer), _as_set(inherited)
        if self.narrowing == "superset" or self.narrowing == "asks":
            return theirs <= mine
        return mine <= theirs

    def merge(
        self, items: Sequence[object], dropped: Sequence[str], nearer: object
    ) -> tuple[Sequence[object], Sequence[str]]:
        out, gone = list(items), list(dropped)
        for item in nearer if isinstance(nearer, list) else [nearer]:
            if isinstance(item, str) and item.startswith("-"):
                gone.append(item[1:])
                out = [x for x in out if x != item[1:]]
            else:
                out.append(item)
        return out, gone


def _as_set(value: object) -> set[str]:
    if isinstance(value, Mapping):
        value = value.get("asks", value.get("hosts", list(value)))
    return {str(v) for v in value} if isinstance(value, list | tuple) else {str(value)}


@dataclass(frozen=True)
class CaseLayerKey:
    pointer: str
    layer: Any

    def values(self, item: Any) -> Mapping[str, object]:
        settings = item.body.get("settings", {})
        return settings if isinstance(settings, Mapping) else {}


@dataclass(frozen=True)
class CaseFragment:
    owner: str
    applies_to: str
    document: Mapping[str, object]
    references: Sequence[FragmentReference] = ()
    expressions: Sequence[FragmentExpression] = ()
    expands: str | None = None
    body: str | None = None
    callee: str | None = None
    layers: Sequence[CaseLayerKey] = ()
    settings: Sequence[CaseSetting] = ()
    needs_output: bool = False
    opens_session: bool = False
    allows_sources: frozenset[str] = frozenset()
    given: Mapping[str, Any] = field(default_factory=dict)
    promised: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    expanded: Sequence[Mapping[str, Any]] = ()
    never_authored: Sequence[str] = ()
    loosening: Sequence[str] = ()

    def facts_given(self, stage: Any, world: CompileWorld | None) -> Mapping[str, Any]:
        return dict(self.given)

    def expand(self, part: Mapping[str, object], where: JsonPointer) -> Sequence[Any]:
        return tuple(to_stage(dict(stage), i) for i, stage in enumerate(self.expanded))

    def promises(self, stage: Any, world: CompileWorld | None) -> Mapping[str, Any]:
        out: dict[str, ResolvedOutputContract] = {}
        for name, promise in self.promised.items():
            schema = None
            ref = promise.get("schema")
            if ref is not None:
                item = item_of(world, Ref(ref)) if world is not None else None
                if item is None:
                    continue  # what needs a world: `validate` cannot say it
                schema = Schema(Ref(ref), item.hash, item.body.get("document", {}))
            out[name] = ResolvedOutputContract(
                stage=Address(stage.key),
                name=name,
                profile=None,
                form=promise.get("form", "text"),
                schema=schema,
                media_type=promise.get("media_type"),
                required=True,
                max_bytes=promise.get("max_bytes"),
                checks=(),
                digest={},
                facts=tuple(
                    DeclaredFact(f["name"], f["pointer"], f["type"])
                    for f in promise.get("facts", ())
                ),
                requires=(),
                set_by={},
            )
        return out

    def loosens(self, field_name: str, mine: object, theirs: object) -> bool:
        return field_name in self.loosening


def build_fragment(data: Mapping[str, Any]) -> CaseFragment:
    return CaseFragment(
        owner=str(data["owner"]),
        applies_to=data["applies_to"],
        document=data.get("document", {"type": "object", "properties": {}}),
        references=tuple(
            FragmentReference(r["pointer"], r["to"]) for r in data.get("references", ())
        ),
        expressions=tuple(
            FragmentExpression(e["pointer"], e["reads"], e.get("roots", {}))
            for e in data.get("expressions", ())
        ),
        expands=data.get("expands"),
        body=data.get("body"),
        callee=data.get("callee"),
        layers=tuple(CaseLayerKey(k["pointer"], k["layer"]) for k in data.get("layers", ())),
        settings=tuple(
            CaseSetting(
                s["name"], s["pointer"], s["rule"], s.get("narrows", "subset"), s.get("bottom")
            )
            for s in data.get("settings", ())
        ),
        needs_output=bool(data.get("needs_output", False)),
        opens_session=bool(data.get("opens_session", False)),
        allows_sources=frozenset(data.get("allows_sources", ())),
        given=data.get("facts_given", {}),
        promised=data.get("promises", {}),
        expanded=data.get("expand_stages", ()),
        never_authored=data.get("never_authored", ()),
        loosening=data.get("loosens", ()),
    )


@dataclass(frozen=True)
class CaseCheck:
    """A registered check that returns the findings the case writes; one of phase `cells` judges
    the cell it names with `judge_cell`."""

    name: str
    owner: str
    phase: Any
    codes: Sequence[str]
    keys: Sequence[str] = ()
    returns: Sequence[Mapping[str, Any]] = ()
    judges: Mapping[str, Any] | None = None

    def lookup_keys(self, document: Mapping[str, object], world: CompileWorld) -> Sequence[str]:
        return tuple(self.keys)

    def run(self, *args: Any) -> Sequence[DraftFinding]:
        if self.judges is not None:
            from mission_control.domain.engine.compiler import judge_cell
            from mission_control.domain.engine.compiler.stage_cells import cell

            stage, cells, where = args[0], args[1], args[2]
            judged = cell(cells, self.judges["cell"])
            if self.judges.get("experience"):
                judged = replace(judged, guarantee=False)
            found = judge_cell(
                judged,
                where,
                stage.address,
                cells.provider,
                self.judges.get("need", "use it"),
            )
            return () if found is None else (found,)
        return tuple(
            DraftFinding(
                f["code"],
                f.get("reason"),
                JsonPointer(f.get("where", "")),
                f.get("what", ""),
                f.get("why", ""),
                Remedy(f.get("text", "")),
            )
            for f in self.returns
        )


def build_check(data: Mapping[str, Any]) -> CaseCheck:
    return CaseCheck(
        name=data["name"],
        owner=str(data["owner"]),
        phase=data["phase"],
        codes=tuple(data.get("codes", ())),
        keys=tuple(data.get("lookup_keys", ())),
        returns=tuple(data.get("returns", ())),
        judges=data.get("judges"),
    )


def register(registries: CompilerRegistries, data: Mapping[str, Any], *, before_03: bool) -> None:
    for kind in data.get("kinds", ()):
        if bool(kind.get("before_03", False)) == before_03:
            registries.register_kind(
                KindEntry(kind["kind"], str(kind.get("owner", "12")), bool(kind["has_runtime"]))
            )
    if before_03:
        return
    for code in data.get("codes", ()):
        registries.register_code(
            CodeEntry(
                code["code"],
                code.get("list", "refusal"),
                str(code.get("owner", "test")),
                tuple(code.get("reasons", ())),
                code.get("kind", "fixable"),
                code.get("retry_safe", False),
                code.get("meaning", ""),
                code.get("what_to_change", ""),
            )
        )
    for fragment in data.get("fragments", ()):
        registries.register_fragment(build_fragment(fragment))
    for check in data.get("checks", ()):
        registries.register_check(build_check(check))
    for standard in data.get("standard_outputs", ()):
        outputs = []
        for output in standard["outputs"]:
            outputs.append(
                ResolvedOutputContract(
                    stage=Address(""),
                    name=output["name"],
                    profile=None,
                    form=output.get("form", "text"),
                    schema=None,
                    media_type=None,
                    required=False,
                    max_bytes=output.get("max_bytes"),
                    checks=(),
                    digest={},
                    facts=(),
                    requires=(),
                    set_by={"form": "built_in"},
                    standard=True,
                )
            )
        if output_schema := standard.get("schema"):
            outputs = [_with_schema_ref(o, output_schema) for o in outputs]
        registries.register_standard_outputs(standard["kind"], str(standard["owner"]), outputs)


def _with_schema_ref(output: ResolvedOutputContract, ref: str) -> ResolvedOutputContract:
    from dataclasses import replace

    return replace(output, schema=Schema(Ref(ref), hash_bytes(ref.encode()), {}))


def make_compiler(case: Mapping[str, Any]) -> Compiler:
    registrations = case.get("registrations") or {}
    from mission_control.domain.engine.compiler.registry.registries import CompilerRegistries

    early = CompilerRegistries()
    register(early, registrations, before_03=True)
    registries = registries_of_03(early)
    register(registries, registrations, before_03=False)
    return Compiler(registries, CelExpressionEvaluator())


# --- one case ------------------------------------------------------------------------------------


@dataclass
class Ran:
    result: Any
    compiler: Compiler
    document: bytes
    fit_lines: dict[str, Any] = field(default_factory=dict)


def run_case(case: Mapping[str, Any], tmp: Path, document: bytes | None = None) -> Ran:
    compiler = make_compiler(case)
    catalog = SeedCatalog(write_seed(tmp, case))
    table = read_provider_table(case)
    document = read_document(case) if document is None else document
    mode = case["mode"]
    if mode == "validate":
        return Ran(compiler.validate(document), compiler, document)
    if mode == "draft":
        world = gather_world(compiler, document, catalog, table)
        if case.get("late_registrations"):
            compiler.compile(document, world, "draft")
            register(compiler.registries, case["late_registrations"], before_03=False)
        result = compiler.compile(document, world, "draft")
        if "forecast" in case and result.resolved is not None:
            extra = compiler.check_forecast(result, case["forecast"], world)
            from dataclasses import replace

            result = replace(
                result,
                refusals=(*result.refusals, *extra.refusals),
                warnings=(*result.warnings, *extra.warnings),
                lock=None if extra.refusals else result.lock,
            )
        return Ran(result, compiler, document)
    if mode == "fit":
        return _fit(case, compiler, catalog, table, document)
    lock_source = edited(case.get("lock_of", "f0.yaml"), None, case.get("lock_of_patch"))
    drafted = compiler.compile(
        lock_source, gather_world(compiler, lock_source, catalog, table), "draft"
    )
    assert drafted.lock is not None, "the manifest the lock is made from must pass"
    entries = dict(drafted.lock.entries)
    added = catalog.read_now([Ref(r) for r in case.get("lock_add", [])])
    for written, exact in added.resolved.items():
        assert exact is not None
        entries[written] = LockEntry(written, exact, added.items[exact].hash)
    for written in case.get("lock_remove", []):
        entries.pop(Ref(written), None)
    lock = Lock(hash_canonical(entries), entries)
    if mode == "locked":
        world = gather_world(compiler, document, catalog, table, lock)
        return Ran(compiler.compile(document, world, "locked"), compiler, document)
    assert drafted.resolved is not None
    host = drafted.resolved.stages[case["host"]["stage"]]
    world = gather_world(compiler, document, catalog, table, lock, host)
    return Ran(compiler.compile_fragment(document, host, world), compiler, document)


def _fit(
    case: Mapping[str, Any],
    compiler: Compiler,
    catalog: SeedCatalog,
    table: ProviderTableSlice,
    document: bytes,
) -> Ran:
    """`fit` as 06 will call it: a `draft` compile on a world read with `providers="all"`, then
    `check_stage_cells` for every provider: the stage's own at the exact ref the catalog resolved,
    every other at its row's pin (03, A5; 18.5)."""
    world = gather_world(compiler, document, catalog, table, providers="all")
    result = compiler.compile(document, world, "draft")
    assert result.resolved is not None
    stage = next(s for s in result.resolved.stages.values() if s.where == case["fit_stage"])
    lines: dict[str, Any] = {}
    for name, row in sorted(table.cells.items()):
        assert row is not None
        provider = (
            stage.provider if stage.provider and stage.provider.startswith(name + "@") else None
        )
        ref = provider or row.provider
        lines[str(ref)] = compiler.check_stage_cells(stage, ref, world)
    return Ran(result, compiler, document, lines)


# --- what is compared ----------------------------------------------------------------------------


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


def compare(expected: Sequence[Mapping[str, Any]], found: Sequence[Any]) -> None:
    seen = [as_seen(f) for f in found]
    assert len(seen) == len(expected), f"expected {len(expected)} findings, found {seen}"
    for want_given, got in zip(expected, seen, strict=True):
        want = {k: v for k, v in want_given.items() if k != "recompile"}
        if "edit" in want:
            want["remedy"] = {**got["remedy"], **want.get("remedy", {}), "edit": want.pop("edit")}
        if "remedy" in want and "text" not in want["remedy"]:
            want["remedy"] = {**got["remedy"], **want["remedy"]}
        picked = {k: got.get(k) for k in want}
        assert picked == want


def recompile_after_edits(
    case: Mapping[str, Any], ran: Ran, expected: Sequence[Mapping[str, Any]], tmp: Path
) -> None:
    """For each finding with an edit, apply it with `apply_edit`, compile again: it is gone."""
    for n, want in enumerate(expected):
        edit = want.get("edit")
        if edit is None or want.get("recompile") is False:
            continue
        document = yaml.safe_load(ran.document)
        changed = apply_edit(
            document, Edit(edit["op"], JsonPointer(edit["pointer"]), edit.get("value"))
        )
        again = run_case(case, tmp / f"again_{n}", dump(changed)).result
        left = [
            f
            for f in (*again.refusals, *again.open_items)
            if (f.code, getattr(f, "reason", None), f.where)
            == (want["code"], want.get("reason"), want["where"])
        ]
        assert not left, f"the edit of {want['code']} left it: {[as_seen(f) for f in left]}"


@pytest.mark.parametrize("path", list_cases())
def test_case(path: Path, tmp_path: Path) -> None:
    case = yaml.safe_load(path.read_text(encoding="utf-8"))
    expect = case["expect"]
    if "pending" in case:
        pytest.skip(f"pending: {case['pending']}")
    if "raises" in expect:
        with pytest.raises(Exception) as raised:
            run_case(case, tmp_path)
        assert type(raised.value).__name__ == expect["raises"], repr(raised.value)
        return
    ran = run_case(case, tmp_path)
    result = ran.result
    if case["mode"] == "validate":
        compare(expect.get("refusals", []), list(result.refusals))
        compare(expect.get("open_items", []), list(result.open_items))
        for text in expect.get("not_checked", []):
            assert any(text in line for line in result.not_checked), result.not_checked
        return
    if expect.get("round_trip"):
        survives_its_canonical_form(result)
    if expect.get("compiles") is False:
        return
    if "outcome" in expect:
        outcome = "refused" if result.refusals else "open" if result.open_items else "passed"
        assert outcome == expect["outcome"], [as_seen(r) for r in result.refusals]
    compare(expect.get("refusals", []), list(result.refusals))
    compare(expect.get("open_items", []), list(result.open_items))
    compare(expect.get("warnings", []), list(result.warnings))
    recompile_after_edits(
        case, ran, [*expect.get("refusals", []), *expect.get("open_items", [])], tmp_path
    )
    if "lock" in expect:
        assert result.lock is not None
        got = {str(w): str(e.exact) for w, e in result.lock.entries.items()}
        assert got == expect["lock"]
    if "graph" in expect:
        assert result.graph is not None
        assert list(result.graph.order) == expect["graph"]["order"]
        assert len(result.transfer_table) == expect["graph"]["transfer_rows"]
    for want in expect.get("effective", []):
        assert result.resolved is not None
        values = (
            result.resolved.workflow
            if want["stage"] == "workflow"
            else result.resolved.stages[want["stage"]].environment
        ).values
        value = values[want["setting"]]
        got = {"value": _plain(value.value), "set_by": value.set_by, "dropped": list(value.dropped)}
        assert {k: got[k] for k in want if k in got} == {k: v for k, v in want.items() if k in got}
    for ref, line in (expect.get("fit_lines") or {}).items():
        compare(line.get("refusals", []), list(ran.fit_lines[ref].refusals))
        compare(line.get("warnings", []), list(ran.fit_lines[ref].warnings))


def survives_its_canonical_form(result: CompileResult) -> None:
    """A8: the result, encoded by the canonical form and decoded by its declared types, is the
    same value; every union is told apart by the decoder, which builds each member's class."""
    encoded = to_json_value(result)
    decoded = from_json_value(CompileResult, encoded)
    assert isinstance(decoded, CompileResult)
    assert canonical_bytes(to_json_value(decoded)) == canonical_bytes(encoded)
    if decoded.graph is not None:
        for stage in decoded.graph.stages.values():
            assert isinstance(stage.join, str | Quorum | Group), stage.join


def _plain(value: object) -> object:
    if isinstance(value, tuple):
        return [_plain(v) for v in value]
    return value
