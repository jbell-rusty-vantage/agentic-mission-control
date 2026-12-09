"""The one runner of the compiler's table of cases (03, 18.1 file 2; 18.3).

Each case is one file of `cases/`, named for what it earns. It holds, in this order, what it expects
(`expect`), the mode, the document and the world. The runner never computes an expected value.
Every case file, and every YAML file the runner reads, is read by the compiler's own reader (YAML
1.2, `yaml_document.read_document`); a patched document is written back as JSON, which is YAML 1.2.

The mode (`mode`): `draft`, `locked`, `compile_fragment`, `validate` or `fit`.

The document, one of:
- `manifest`: a file of `fixtures/manifests/`, byte for byte (the examples of 5.10, F0, F1);
- `base` (`f0.yaml` or another file there), changed by `text_edits` (each `{old, new}`, `old`
  occurring exactly once, applied in order to the text: for what only text can say, an anchor, a
  tag, a key written twice) and then by `patch` (RFC 6902 operations `{op, path, value}` whose
  `path` is a manifest pointer, applied with `apply_edit` to the parsed document);
- `manifest_text`: the document's text;
- and `pad_to`: the document padded with a comment line to exactly that many bytes.

The world:
- `seed` (`f0` or `f1`, or `shipped`: the seed directory that ships) with `seed_files` (a path
  under the seed directory to an item file's text, or null to remove the file);
- `provider_rows`: files of the Provider table fixture (`capabilities.yaml`,
  `providers/<id>.yaml`) to add or replace, or null to remove; a row holds a cell for every
  capability, and one the fixture leaves out is `absent` (06, 5.7);
- `lock_of` (a file of `fixtures/manifests/`, changed by `lock_of_patch`) for `locked`,
  `compile_fragment` and `fit`: the lock a `draft` compile of it returns, with an entry for each
  ref of `lock_add` and none for each ref of `lock_remove`;
- `host: {stage}`: for `compile_fragment`, the host, a stage of that `draft` compile;
- `registrations`: test registrations made in the test registries before the first call (03, 18.3,
  "(fragment: NN)"): `kinds` (`{kind, owner, has_runtime}`), `fragments`, `checks`, `codes`,
  `standard_outputs` (`{kind, owner, outputs, schema}`); see `build_fragment` and `build_check`
  for their keys. Each is registered after 03's registrations, or before them, as an owner
  registering first, when it writes `before_03: true`. `late_registrations`, of the same form,
  are made after a first compile of the document, and the document is compiled again;
- `forecast`: a forecast, as data, given to `check_forecast` after a `draft` compile whose result
  has a resolved graph; its findings are added to the compile's for `outcome` and the lists, as
  the draft check (MCB-10) will add them; the lock is judged on the compile's own result;
- `fit_stage`: for `fit`, the manifest pointer of the stage judged on every provider of the table;
- `sandbox_world`: the values of 10's lookup `sandbox_rules` (`secrets`, `ceiling`, `own_hosts`), as
  `SandboxWorld` serves them; absent, no secret, the ceiling `*` and no own host.

What it expects (`expect`):
- `outcome` (`passed`, `refused`, `open`); with it, a `draft` compile's own result holds a lock
  when it passed and none when it refused or left something open (A8);
- `refusals`, `open_items` and `warnings`, each a list compared in order, entry by entry, on the
  fields the entry writes and only those: `code`, `reason`, `where`, `what`, `why`, `retry_safe`,
  `see`, `kind`, `fingerprint`, `detail_ref` (the hash of the refusal's detail by 5.9), `remedy`
  (its `text` and `edit` as written) or `edit` alone (the remedy's edit); `what_has` and `why_has`
  (texts each found in `what` or `why`). An entry that writes no edit asserts that the edit is
  null. For each entry whose edit is not null, the runner applies the edit with `apply_edit`,
  compiles again and asserts that the finding is gone (R-03-52); `recompile: false` skips that;
- `not_checked`: for `validate`, texts each found in one line of `not_checked`;
- `lock` (each ref as written to its exact ref), `lock_hashes` (each ref as written to its
  entry's hash), `graph` (`order`, `transfer_rows`, and by stage address `children`,
  `expanded_from`, `kind_fields` and `environment`, each field compared as written),
  `effective` (`{stage, setting, value, set_by, dropped}`, `stage` an address or `workflow`),
  `reads` (how many reads the `needs` loop made);
- `fit_lines`: for `fit`, by provider ref, `{refusals, warnings, placements}` compared as above
  (`placements`: by binding, the placement planned for each source);
- `placements`: by stage address, the compile's planned placements, as for `fit_lines`;
- `code_reasons`: by code, the reasons its entry in the registry of codes holds, in order;
- `round_trip`: the result survives A8's canonical form (`compiles: false`: only that, with a
  graph);
- `raises` (the name of the exception the compile or a registration raises, a defect),
  `raises_naming` (a text its message holds), `same_result` (with `late_registrations`: the
  compiles before and after the refused registration give the same result).

What other tests import from here: the same-bytes test (18.6) `register`, `write_seed`,
`read_provider_table`, `gather_world` and `FIXTURES`; the evaluator's and the resolver's runners
`read_yaml`.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, fields, is_dataclass, replace
from pathlib import Path
from typing import Any

import pytest
from tests.tables.compiler.file_catalog import SeedCatalog

from mission_control.application.catalog.catalog import SHIPPED_SEED_DIR
from mission_control.domain.agents.lifecycle_events import LIFECYCLE_EVENTS
from mission_control.domain.engine.canonical_json import (
    decode_value,
    encode_value,
    hash_bytes,
    hash_canonical,
    write_canonical,
)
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
    encode_remedy,
    judge_cell,
    registries_of_03,
    release_registries,
    write_detail,
)
from mission_control.domain.engine.compiler.accepted_names import find_item
from mission_control.domain.engine.compiler.compile_types import (
    EffectiveValue,
    FragmentExpression,
    FragmentReference,
)
from mission_control.domain.engine.compiler.manifest_parse import to_stage
from mission_control.domain.engine.compiler.manifest_types import DeclaredFact
from mission_control.domain.engine.compiler.stage_cells import read_cell
from mission_control.domain.engine.compiler.yaml_document import ParsedDocument
from mission_control.domain.engine.compiler.yaml_document import (
    read_document as read_yaml_document,
)
from mission_control.domain.engine.expressions import CelExpressionEvaluator

HERE = Path(__file__).resolve().parent
CASES = HERE / "cases"
FIXTURES = HERE / "fixtures"
TENANT = TenantId("00000000-0000-0000-0000-000000000001")
OWNER = PrincipalId("00000000-0000-0000-0000-000000000002")
RELEASE = "dev"
MAX_READS = 8  # A9: at most eight reads, then the loop is a defect


def list_cases() -> list[Any]:
    return [pytest.param(path, id=path.stem) for path in sorted(CASES.glob("*.yaml"))]


def read_yaml(data: str | bytes) -> Any:
    """A YAML text, read by the compiler's own reader (YAML 1.2, the manifest's rules)."""
    raw = data.encode("utf-8") if isinstance(data, str) else data
    parsed = read_yaml_document(raw, limit=len(raw) + 1)
    assert isinstance(parsed, ParsedDocument), parsed.what
    return parsed.value


def write_json(document: Mapping[str, Any]) -> bytes:
    """A document written back as JSON, which is YAML 1.2."""
    return json.dumps(document, ensure_ascii=False, indent=1).encode("utf-8") + b"\n"


# --- the document --------------------------------------------------------------------------------


def read_document(case: Mapping[str, Any]) -> bytes:
    if "manifest_text" in case:
        data = str(case["manifest_text"]).encode("utf-8")
    elif "manifest" in case:
        data = (FIXTURES / "manifests" / case["manifest"]).read_bytes()
    else:
        data = edit_manifest(case["base"], case.get("text_edits"), case.get("patch"))
    return pad(data, case.get("pad_to"))


def edit_manifest(base: str, text_edits: Any, patch: Any) -> bytes:
    """A file of `fixtures/manifests/`, with its text edits, then its patch."""
    text = (FIXTURES / "manifests" / base).read_text(encoding="utf-8")
    for change in text_edits or ():
        assert text.count(change["old"]) == 1, f"`{change['old']}` does not occur exactly once"
        text = text.replace(change["old"], change["new"])
    if not patch:
        return text.encode("utf-8")
    document: Mapping[str, Any] = read_yaml(text)
    for op in patch:
        document = apply_edit(document, Edit(op["op"], JsonPointer(op["path"]), op.get("value")))
    return write_json(document)


def pad(data: bytes, size: int | None) -> bytes:
    """The document padded with a comment line to exactly `size` bytes (`pad_to`)."""
    if size is None:
        return data
    room = size - len(data) - 2
    assert room >= 0, "the document is already larger than `pad_to`"
    return data + b"#" + b" " * room + b"\n"


# --- the world -----------------------------------------------------------------------------------


def write_seed(tmp: Path, case: Mapping[str, Any]) -> Path:
    """The case's seed directory, copied: `f0` or `f1` (a fixture), or `shipped`, the directory
    that ships with Mission Control (`SHIPPED_SEED_DIR`); then changed by `seed_files`."""
    seed = tmp / "seed"
    name = case.get("seed", "f0")
    shutil.copytree(SHIPPED_SEED_DIR if name == "shipped" else FIXTURES / f"seed_{name}", seed)
    for name, text in (case.get("seed_files") or {}).items():
        target = seed / name
        if text is None:
            target.unlink()
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(str(text).encode("utf-8"))
    return seed


@dataclass(frozen=True)
class FixtureTable(ProviderTableSlice):
    routes: Mapping[str, object] = field(default_factory=dict)


def read_provider_table(case: Mapping[str, Any]) -> ProviderTableSlice:
    """The Provider table fixture, in the form of 06's files (06, 5.7), as 03's `Cell` reads it: a
    row holds one cell for every capability, and one the fixture leaves out is `absent`."""
    routes: dict[str, object] = {}
    base = FIXTURES / "provider_table"
    texts: dict[str, str | None] = {
        "capabilities.yaml": (base / "capabilities.yaml").read_text(encoding="utf-8")
    }
    for file in sorted((base / "providers").glob("*.yaml")):
        texts[f"providers/{file.name}"] = file.read_text(encoding="utf-8")
    texts.update(case.get("provider_rows") or {})
    capabilities = read_yaml(texts["capabilities.yaml"] or "")["capabilities"]
    classes = {c["key"]: c["class"] for c in capabilities}
    absent = {"level": "absent", "proof_state": "not_read", "stability": "ga"}
    cells: dict[str, ProviderCells | None] = {}
    for name, text in sorted(texts.items()):
        if not name.startswith("providers/") or text is None:
            continue
        row = read_yaml(text)
        for key, changes in (
            (case.get("provider_cell_changes") or {}).get(row["provider"], {}).items()
        ):
            row["cells"].setdefault(key, {}).update(changes)
        routes.update(
            {f"{row['provider']}/{key}": cell.get("route") for key, cell in row["cells"].items()}
        )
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
    version = hash_bytes(write_canonical({k: v or "" for k, v in texts.items()}))
    return FixtureTable(str(version), cells, routes=routes)


# The lookup `sandbox_rules` of the case being run (10, 7.3); `run_case` sets it.
SANDBOX_WORLD: dict[str, Any] = {}
# The installation's default sandbox provider is Daytona (FV-D263 as amended 2026-12-09): every
# case's tenant has stored its key, unless the case says `without_daytona_key: true`.
DAYTONA_KEY = {"state": "active", "hosts": ["api.daytona.com"]}
NO_SANDBOX_WORLD = {"secrets": {"daytona_api_key": DAYTONA_KEY}, "ceiling": ["*"], "own_hosts": []}


def count_reads(
    compiler: Compiler,
    document: bytes,
    catalog: SeedCatalog,
    table: ProviderTableSlice,
    lock: Lock | None = None,
    host: Any = None,
    providers: str = "named",
) -> tuple[CompileWorld, int]:
    """A9's loop over `needs`: read what the document asks for until it asks for nothing, at most
    eight reads; with `providers="all"`, every provider's cells and its catalog item at its pin
    too. The world, and how many reads were made."""
    asked: list[Ref] = []
    exact_items = {item.ref: item for item in catalog.read_now(_list_refs(catalog)).items.values()}
    known: set[str] = set()
    if providers == "all":
        known = set(table.cells)
        asked += [row.provider for row in table.cells.values() if row is not None]
    world = _make_world(catalog.read_now(asked), table, lock, exact_items, frozenset(asked), known)
    for reads in range(MAX_READS + 1):
        missing = compiler.needs(document, world, host)
        if not missing:
            return world, reads
        assert reads < MAX_READS, "needs still asks for something after eight reads"
        for need in missing:
            if need.kind == "catalog_item" and need.ref is not None:
                asked.append(Ref(need.ref))
            elif need.kind == "provider" and need.ref is not None:
                known.add(need.ref)
        read = catalog.read_now(asked)
        world = _make_world(read, table, lock, exact_items, frozenset(asked), known)
    raise AssertionError("unreachable")


def gather_world(
    compiler: Compiler,
    document: bytes,
    catalog: SeedCatalog,
    table: ProviderTableSlice,
    lock: Lock | None = None,
    host: Any = None,
    providers: str = "named",
) -> CompileWorld:
    return count_reads(compiler, document, catalog, table, lock, host, providers)[0]


def _list_refs(catalog: SeedCatalog) -> list[Ref]:
    refs = []
    for path in catalog.directory.rglob("*.yaml"):
        name, _, version = path.stem.partition("@")
        refs.append(Ref(f"{path.parent.name}:{name}@{version}"))
    return refs


def _make_world(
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
        lookups={
            "hooks_per_provider": {
                f"{name}/hook_at_{event}": table.routes.get(f"{name}/hook_at_{event}")
                if isinstance(table, FixtureTable)
                else None
                for name in known
                for event in LIFECYCLE_EVENTS
            },
            "sandbox_rules": dict(SANDBOX_WORLD or NO_SANDBOX_WORLD),
        },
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
                item = find_item(world, Ref(ref)) if world is not None else None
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
    the cell it names with `judge_cell` (`judges`: `cell`, `need`, `experience` to read it as an
    experience, `five_arguments` to call `judge_cell` as 03 writes the call, without the stage's
    own pointer)."""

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
            stage, cells, where = args[0], args[1], args[2]
            judged = read_cell(cells, self.judges["cell"])
            if self.judges.get("experience"):
                judged = replace(judged, guarantee=False)
            call = (judged, where, stage.address, cells.provider, self.judges.get("need", "use it"))
            if self.judges.get("five_arguments"):  # as 03's 7.3 and A5 write the call
                found = judge_cell(*call)
            else:
                found = judge_cell(*call, stage_where=stage.where)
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


def register(
    registries: CompilerRegistries,
    data: Mapping[str, Any],
    *,
    before_03: bool,
    seed: Path | None = None,
) -> None:
    """The registrations of `data` whose `before_03` is `before_03` (false when not written):
    those made before 03 registers, as an owner registering first, or after."""

    def chosen(key: str) -> list[Mapping[str, Any]]:
        return [
            item for item in data.get(key, ()) if bool(item.get("before_03", False)) == before_03
        ]

    for kind in chosen("kinds"):
        registries.register_kind(
            KindEntry(kind["kind"], str(kind.get("owner", "12")), bool(kind["has_runtime"]))
        )
    for code in chosen("codes"):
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
    for fragment in chosen("fragments"):
        registries.register_fragment(build_fragment(fragment))
    for check in chosen("checks"):
        registries.register_check(build_check(check))
    for standard in chosen("standard_outputs"):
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
            outputs = [_with_schema(o, output_schema, seed) for o in outputs]
        registries.register_standard_outputs(standard["kind"], str(standard["owner"]), outputs)


def _with_schema(
    output: ResolvedOutputContract, ref: str, seed: Path | None
) -> ResolvedOutputContract:
    """A standard output's schema: the item the seed directory holds for the ref."""
    assert seed is not None, "a standard output's schema is read from the seed directory"
    read = SeedCatalog(seed).read_now([Ref(ref)])
    exact = read.resolved[Ref(ref)]
    assert exact is not None, f"the seed directory holds no {ref}"
    item = read.items[exact]
    document = item.body.get("document", {})
    return replace(output, schema=Schema(Ref(ref), item.hash, document))


def make_compiler(case: Mapping[str, Any], seed: Path | None = None) -> Compiler:
    """03's registries with the case's registrations: each one that writes `before_03: true`
    before 03 registers, as an owner registering first, and the others after; the schema of a
    standard output read from the seed."""
    registrations = case.get("registrations") or {}
    early = CompilerRegistries()
    register(early, registrations, before_03=True)
    # These chapter 03 tables install their own stage owners and probe the pre-dynamic release.
    registries = (
        registries_of_03(early)
        if case.get("compiler_only")
        else release_registries(early, dynamic_stages=False)
    )
    register(registries, registrations, before_03=False, seed=seed)
    return Compiler(registries, CelExpressionEvaluator())


# --- one case ------------------------------------------------------------------------------------


@dataclass
class CaseRun:
    result: Any  # with the forecast's findings added, as the draft check adds them
    compiled: Any  # the compile's own result
    document: bytes
    reads: int = 0
    fit_lines: dict[str, Any] = field(default_factory=dict)
    registries: CompilerRegistries | None = None


def run_case(case: Mapping[str, Any], tmp: Path, document: bytes | None = None) -> CaseRun:
    seed = write_seed(tmp, case)
    compiler = make_compiler(case, seed)
    SANDBOX_WORLD.clear()
    world = dict(case.get("sandbox_world") or {})
    if isinstance(world.get("secrets"), Mapping) and not case.get("without_daytona_key"):
        world["secrets"] = {"daytona_api_key": DAYTONA_KEY, **world["secrets"]}
    SANDBOX_WORLD.update({**NO_SANDBOX_WORLD, **world})
    return replace(_run_mode(case, compiler, seed, document), registries=compiler.registries)


def _run_mode(
    case: Mapping[str, Any], compiler: Compiler, seed: Path, document: bytes | None
) -> CaseRun:
    catalog = SeedCatalog(seed)
    table = read_provider_table(case)
    document = read_document(case) if document is None else document
    mode = case["mode"]
    if mode == "validate":
        validated = compiler.validate(document)
        return CaseRun(validated, validated, document)
    if mode == "draft":
        world, reads = count_reads(compiler, document, catalog, table)
        if case.get("late_registrations"):
            return _late(case, compiler, world, document, seed)
        compiled = compiler.compile(document, world, "draft")
        result = compiled
        if "forecast" in case and compiled.resolved is not None:
            extra = compiler.check_forecast(compiled, case["forecast"], world)
            result = replace(
                compiled,
                refusals=(*compiled.refusals, *extra.refusals),
                warnings=(*compiled.warnings, *extra.warnings),
            )
        return CaseRun(result, compiled, document, reads)
    if mode == "fit":
        return _fit(case, compiler, catalog, table, document)
    lock_source = edit_manifest(case.get("lock_of", "f0.yaml"), None, case.get("lock_of_patch"))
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
        world, reads = count_reads(compiler, document, catalog, table, lock)
        compiled = compiler.compile(document, world, "locked")
        return CaseRun(compiled, compiled, document, reads)
    assert drafted.resolved is not None
    host = drafted.resolved.stages[case["host"]["stage"]]
    world, reads = count_reads(compiler, document, catalog, table, lock, host)
    compiled = compiler.compile_fragment(document, host, world)
    return CaseRun(compiled, compiled, document, reads)


class LateRegistrationRefused(Exception):
    """Holds the error a late registration raised and the compiles before and after it."""

    def __init__(self, error: Exception, before: CompileResult, after: CompileResult) -> None:
        super().__init__(str(error))
        self.error = error
        self.before = before
        self.after = after


def _late(
    case: Mapping[str, Any],
    compiler: Compiler,
    world: CompileWorld,
    document: bytes,
    seed: Path,
) -> CaseRun:
    """7.3 invariant 9: a registration after the first call raises, and the next compile gives
    the result the first gave."""
    before = compiler.compile(document, world, "draft")
    try:
        register(compiler.registries, case["late_registrations"], before_03=False, seed=seed)
    except Exception as error:  # the registration's defect, held with both compiles
        after = compiler.compile(document, world, "draft")
        raise LateRegistrationRefused(error, before, after) from error
    after = compiler.compile(document, world, "draft")
    return CaseRun(after, after, document)


def _fit(
    case: Mapping[str, Any],
    compiler: Compiler,
    catalog: SeedCatalog,
    table: ProviderTableSlice,
    document: bytes,
) -> CaseRun:
    """`fit` as 06 will call it: a `draft` compile on a world read with `providers="all"`, then
    `check_stage_cells` for every provider: the stage's own at the exact ref the catalog resolved,
    every other at its row's pin (03, A5; 18.5)."""
    world, reads = count_reads(compiler, document, catalog, table, providers="all")
    result = compiler.compile(document, world, "draft")
    assert result.resolved is not None
    stage = next(s for s in result.resolved.stages.values() if s.where == case["fit_stage"])
    lines: dict[str, Any] = {}
    for name, row in sorted(table.cells.items()):
        assert row is not None
        own = stage.provider if stage.provider and stage.provider.startswith(name + "@") else None
        ref = own or row.provider
        lines[str(ref)] = compiler.check_stage_cells(stage, ref, world)
    return CaseRun(result, result, document, reads, lines)


# --- what is compared ----------------------------------------------------------------------------

FIELDS = ("code", "reason", "where", "what", "why", "retry_safe", "see", "kind", "fingerprint")


def compare(expected: Sequence[Mapping[str, Any]], found: Sequence[Any]) -> None:
    """Each found finding against its entry, on the fields the entry writes and only those."""
    assert len(found) == len(expected), (
        f"expected {len(expected)} findings, found {[_show(f) for f in found]}"
    )
    for want, got in zip(expected, found, strict=True):
        for name in FIELDS:
            if name in want:  # an open item has no `reason`: it reads as null
                assert getattr(got, name, None) == want[name], (name, _show(got))
        if "detail_ref" in want:
            assert str(hash_bytes(write_detail(got))) == want["detail_ref"], _show(got)
        remedy = encode_remedy(got.remedy)
        written = want.get("remedy", {})
        for name in ("text", "edit"):
            if name in written:
                assert remedy[name] == written[name], (name, _show(got))
        if "edit" in want:
            assert remedy["edit"] == want["edit"], _show(got)
        if "edit" not in want and "edit" not in written:
            assert remedy["edit"] is None, f"a line that names no edit: {_show(got)}"
        for text in want.get("what_has", ()):
            assert text in got.what, (text, got.what)
        for text in want.get("why_has", ()):
            assert text in got.why, (text, got.why)


def _show(finding: Any) -> dict[str, Any]:
    shown = {name: getattr(finding, name) for name in FIELDS if hasattr(finding, name)}
    shown["remedy"] = encode_remedy(finding.remedy)
    return shown


def _edit_of(want: Mapping[str, Any]) -> Any:
    if "edit" in want:
        return want["edit"]
    return want.get("remedy", {}).get("edit")


def recompile_after_edits(
    case: Mapping[str, Any], run: CaseRun, expected: Sequence[Mapping[str, Any]], tmp: Path
) -> None:
    """For each finding with an edit, apply it with `apply_edit`, compile again: it is gone."""
    for n, want in enumerate(expected):
        edit = _edit_of(want)
        if edit is None or want.get("recompile") is False:
            continue
        document = read_yaml(run.document)
        changed = apply_edit(
            document, Edit(edit["op"], JsonPointer(edit["pointer"]), edit.get("value"))
        )
        again = run_case(case, tmp / f"again_{n}", write_json(changed)).result
        left = [
            f
            for f in (*again.refusals, *again.open_items)
            if (f.code, getattr(f, "reason", None), f.where)
            == (want["code"], want.get("reason"), want["where"])
        ]
        assert not left, f"the edit of {want['code']} left it: {[_show(f) for f in left]}"


def outcome_of(result: Any) -> str:
    return "refused" if result.refusals else "open" if result.open_items else "passed"


@pytest.mark.parametrize("path", list_cases())
def test_case(path: Path, tmp_path: Path) -> None:
    case = read_yaml(path.read_bytes())
    expect = case["expect"]
    if "raises" in expect:
        check_raises(case, expect, tmp_path)
        return
    run = run_case(case, tmp_path)
    result = run.result
    if "outcome" in expect:
        assert outcome_of(result) == expect["outcome"], [_show(r) for r in result.refusals]
    if case["mode"] == "validate":
        compare(expect.get("refusals", []), list(result.refusals))
        compare(expect.get("open_items", []), list(result.open_items))
        assert not expect.get("warnings"), "validate returns no warning"
        for text in expect.get("not_checked", []):
            assert any(text in line for line in result.not_checked), result.not_checked
        return
    if expect.get("round_trip"):
        assert result.graph is not None, "a round trip of the graph's form needs a graph"
        survives_its_canonical_form(result)
    if expect.get("compiles") is False:
        return
    check_lock(case, run)
    compare(expect.get("refusals", []), list(result.refusals))
    compare(expect.get("open_items", []), list(result.open_items))
    compare(expect.get("warnings", []), list(result.warnings))
    recompile_after_edits(
        case, run, [*expect.get("refusals", []), *expect.get("open_items", [])], tmp_path
    )
    check_product(expect, run)


def check_raises(case: Mapping[str, Any], expect: Mapping[str, Any], tmp: Path) -> None:
    with pytest.raises(Exception) as raised:
        run_case(case, tmp)
    error = raised.value
    if isinstance(error, LateRegistrationRefused):
        if expect.get("same_result"):
            assert write_canonical(encode_value(error.before)) == write_canonical(
                encode_value(error.after)
            ), "a refused registration changed the next compile"
        error = error.error
    assert type(error).__name__ == expect["raises"], repr(error)
    if "raises_naming" in expect:
        assert expect["raises_naming"] in str(error), str(error)


def check_lock(case: Mapping[str, Any], run: CaseRun) -> None:
    """A `draft` compile's own result holds a lock when nothing refused and nothing is open, and
    only then (R-03-21; A8); `locked` mode returns none."""
    compiled = run.compiled
    if case["mode"] in ("draft", "fit") and outcome_of(compiled) == "passed":
        assert compiled.lock is not None, "a compile that passed returns a lock"
    else:
        assert compiled.lock is None, "a lock beside a refusal or an open item, or in locked mode"


def check_product(expect: Mapping[str, Any], run: CaseRun) -> None:
    result = run.result
    if expect.get("read_historical_result"):
        historical = encode_value(result)
        del historical["resolved"]["workflow_fields"]
        restored = decode_value(CompileResult, historical)
        assert restored.resolved.workflow_fields == {}
        assert encode_value(restored.graph) == historical["graph"]
    if "lock" in expect:
        assert result.lock is not None
        assert {str(w): str(e.exact) for w, e in result.lock.entries.items()} == expect["lock"]
    if "lock_hashes" in expect:
        assert result.lock is not None
        got = {str(w): str(e.hash) for w, e in result.lock.entries.items()}
        assert got == expect["lock_hashes"]
    if "reads" in expect:
        assert run.reads == expect["reads"]
    if "graph" in expect:
        assert result.graph is not None
        assert list(result.graph.order) == expect["graph"]["order"]
        assert len(result.transfer_table) == expect["graph"]["transfer_rows"]
        for address, children in (expect["graph"].get("children") or {}).items():
            assert list(result.graph.stages[address].children) == children
        for address, entry in (expect["graph"].get("expanded_from") or {}).items():
            assert result.graph.stages[address].expanded_from == entry
        for address, written in (expect["graph"].get("kind_fields") or {}).items():
            got = result.graph.stages[address].kind_fields
            assert {name: got.get(name) for name in written} == written, address
        for address, written in (expect["graph"].get("environment") or {}).items():
            got = result.graph.stages[address].environment.values
            assert {n: _plain(got[n].value) for n in written} == written, address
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
        compare(line.get("refusals", []), list(run.fit_lines[ref].refusals))
        compare(line.get("warnings", []), list(run.fit_lines[ref].warnings))
        if "placements" in line:
            assert _listed(run.fit_lines[ref].placements) == line["placements"], ref
    for address, placements in (expect.get("placements") or {}).items():
        assert result.resolved is not None
        assert _listed(result.resolved.stages[address].placements) == placements, address
    for code, reasons in (expect.get("code_reasons") or {}).items():
        assert run.registries is not None
        assert list(run.registries.entry(code).reasons) == reasons, code


def survives_its_canonical_form(result: CompileResult) -> None:
    """A8 and 18.3: the result, encoded by the canonical form and decoded by its declared types,
    equals the one compiled. The one field typed `object`, `EffectiveValue.value`, decodes a JSON
    array as a list where the compile holds a tuple: that field alone is read with every list a
    tuple, on both sides."""
    encoded = encode_value(result)
    decoded = decode_value(CompileResult, encoded)
    assert _with_values_frozen(decoded) == _with_values_frozen(result)
    assert write_canonical(encode_value(decoded)) == write_canonical(encoded)


def _with_values_frozen(value: Any) -> Any:
    """The value with each `EffectiveValue.value` read with its lists as tuples; all else as is."""
    if isinstance(value, EffectiveValue):
        return replace(value, value=_frozen(value.value))
    if is_dataclass(value) and not isinstance(value, type):
        changed = {
            f.name: _with_values_frozen(getattr(value, f.name)) for f in fields(value) if f.init
        }
        return replace(value, **changed)
    if isinstance(value, Mapping):
        return {key: _with_values_frozen(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return tuple(_with_values_frozen(item) for item in value)
    if isinstance(value, list):
        return [_with_values_frozen(item) for item in value]
    return value


def _frozen(value: object) -> object:
    if isinstance(value, list | tuple):
        return tuple(_frozen(item) for item in value)
    return value


def _listed(placements: Mapping[str, Sequence[object]]) -> dict[str, list[object]]:
    return {binding: list(planned) for binding, planned in placements.items()}


def _plain(value: object) -> object:
    if isinstance(value, tuple):
        return [_plain(v) for v in value]
    return value
