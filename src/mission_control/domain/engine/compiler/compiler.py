"""The Compiler (03, 7.3): one pure compiler in two modes, over four registries.

    Compiler(registries, evaluator)
      .validate(manifest) -> ValidateResult                      passes 1 to 6, 9, 11; no world
      .needs(document, world, host=None) -> [WorldNeed]          what a document asks of the world
      .compile(manifest, world, mode) -> CompileResult           the thirteen passes of A1
      .compile_fragment(fragment, host, world) -> CompileResult  A11, in `locked` mode
      .check_stage_cells(stage, provider, world) -> StageCellsResult   A5; `fit` calls it
      .check_forecast(result, forecast, world) -> ForecastFindings     A12
      .functions() -> [ExpressionFunction]                       the Expression evaluator's list

It calls no network, no clock, no model and no database: everything it reads arrives in its
arguments. The same bytes, world and mode give the same result, byte for byte (R-03-40). The
registries close at its first call (7.3, invariant 9).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from mission_control.domain.engine.compiler.canonical_json import hash_bytes
from mission_control.domain.engine.compiler.compile_state import (
    Compilation,
    RegistryError,
)
from mission_control.domain.engine.compiler.compile_types import (
    CompileMode,
    CompileResult,
    CompileWorld,
    EdgeConsumer,
    ForecastFindings,
    ResolvedStage,
    StageCellsResult,
    ValidateResult,
    WorldNeed,
)
from mission_control.domain.engine.compiler.contracts.contract_resolver import ContractResolver
from mission_control.domain.engine.compiler.findings import DraftFinding, Findings, Remedy
from mission_control.domain.engine.compiler.graph_passes import (
    check_cycles,
    check_keys_and_scope,
    check_kinds,
    check_references,
    expand_entries,
)
from mission_control.domain.engine.compiler.layer_rules import combine_layers
from mission_control.domain.engine.compiler.manifest_parse import (
    read_manifest,
    schema_findings,
    stage_findings,
    to_manifest,
    to_stages,
)
from mission_control.domain.engine.compiler.manifest_pointer import join
from mission_control.domain.engine.compiler.manifest_types import JsonPointer, Ref
from mission_control.domain.engine.compiler.names_and_lock import (
    calls_of,
    draft_refusal,
    item_of,
    named_refs,
    reached_refs,
    resolve_names,
)
from mission_control.domain.engine.compiler.product import build_product
from mission_control.domain.engine.compiler.registry.registered_check import CellsCheck
from mission_control.domain.engine.compiler.registry.registries import CompilerRegistries
from mission_control.domain.engine.compiler.resolve_contracts import resolve_contracts
from mission_control.domain.engine.compiler.stage_cells import (
    StageJudgement,
    judge_needs,
    judge_stage,
    provider_pointer,
)
from mission_control.domain.engine.compiler.stage_expressions import compile_expressions
from mission_control.domain.engine.compiler.yaml_document import ParsedDocument
from mission_control.domain.engine.expressions import ExpressionEvaluator, ExpressionFunction

__all__ = ["Compiler", "RegistryError"]

# What `validate` cannot judge with no world, one line each (7.5; 9.4).
NOT_CHECKED = (
    "names: every ref is resolved against the tenant's catalog, and locked, by `check`",
    "layers: profile layers, and what an authority setting inherits from them, by `check`",
    "contracts: contract profiles, schemas, checks and the cover of every binding, by `check`",
    "cells: every stage against its provider's cells at its pin, by `check` and `fit`",
    "registered checks of phase `compile`, `cells` and `forecast`, by `check`",
)


class Compiler:
    """The compiler of one process: its registries are closed by its first call (invariant 9)."""

    def __init__(self, registries: CompilerRegistries, evaluator: ExpressionEvaluator) -> None:
        self.registries = registries
        self.evaluator = evaluator
        self.resolver = ContractResolver()

    def functions(self) -> Sequence[ExpressionFunction]:
        """The functions an expression may call: the Expression evaluator's list (R-03-35)."""
        return self.evaluator.functions()

    # --- validate -------------------------------------------------------------------------------

    def validate(self, manifest: bytes) -> ValidateResult:
        """Passes 1 to 6, the test of pass 9 for a missing output, and the whole expression compile
        of pass 11, with no world (A1, `validate`; R-03-10). A fact `validate` cannot see, and what
        a fragment cannot say with no world, is a line of `not_checked`."""
        self.registries.close()
        state = self._start(manifest, None, "draft", host=None)
        if isinstance(state, CompileResult):
            return ValidateResult(tuple(state.refusals), (), NOT_CHECKED)
        state.mark_from_findings()
        expand_entries(state)  # 2
        check_kinds(state)  # 3
        check_keys_and_scope(state)  # 4
        check_references(state)  # 5
        check_cycles(state)  # 6
        state.mark_from_findings()
        for stage in state.whole_stages():  # 9: only the test that needs the kind's fragment
            fragment = self.registries.fragment(stage.decl.kind)
            if fragment is not None and fragment.needs_output and not stage.decl.outputs:
                state.add(_output_missing(stage.decl.key, stage.decl.kind, stage.where), step=9)
        compile_expressions(state)  # 11
        refusals, open_items, _ = state.findings.complete(
            state.document_hash, self.registries.terms, state.order, locked=False
        )
        lines = (*NOT_CHECKED, *dict.fromkeys(state.not_checked))
        return ValidateResult(tuple(refusals), tuple(open_items), lines)

    # --- compile --------------------------------------------------------------------------------

    def compile(self, manifest: bytes, world: CompileWorld, mode: CompileMode) -> CompileResult:
        self.registries.close()
        state = self._start(manifest, world, mode, host=None)
        return state if isinstance(state, CompileResult) else self._run(state)

    def compile_fragment(
        self, fragment: bytes, host: ResolvedStage, world: CompileWorld
    ) -> CompileResult:
        """A11: the passes in `locked` mode on a planner stage's graph fragment, whose stages
        inherit the host stage's effective environment as the layer `host_stage`."""
        self.registries.close()
        state = self._start(fragment, world, "locked", host=host)
        return state if isinstance(state, CompileResult) else self._run(state)

    def _start(
        self,
        data: bytes,
        world: CompileWorld | None,
        mode: CompileMode,
        host: ResolvedStage | None,
    ) -> Compilation | CompileResult:
        document_hash = hash_bytes(data)
        parsed = read_manifest(data)
        if not isinstance(parsed, ParsedDocument):  # 1.1, 1.2: the compile ends
            findings = Findings()
            findings.add(parsed, step=1)
            refusals, _, _ = findings.complete(
                document_hash, self.registries.terms, lambda _w: (), locked=False
            )
            return CompileResult(tuple(refusals), (), (), None, None, None, ())
        state = Compilation(
            registries=self.registries,
            evaluator=self.evaluator,
            resolver=self.resolver,
            world=world,
            mode=mode,
            document=parsed.value,
            positions=parsed.positions,
            document_hash=document_hash,
            host=host,
        )
        schema = self._schema(fragment=host is not None)
        for draft in schema_findings(parsed.value, schema, self._kind_keys):  # 1.3
            state.add(draft, step=1)
        if host is None:
            state.manifest = to_manifest(parsed.value)
            state.set_stages(state.manifest.workflow.stages, ("workflow", "stages"))
        else:
            state.set_stages(to_stages(parsed.value.get("stages")), ("stages",))
        paths = [s.path for s in state.stages]
        for draft in stage_findings(parsed.value, paths, self._standard_names):
            state.add(draft, step=1)
        return state

    def _run(self, state: Compilation) -> CompileResult:
        state.mark_from_findings()
        expand_entries(state)  # 2
        check_kinds(state)  # 3
        check_keys_and_scope(state)  # 4
        check_references(state)  # 5
        check_cycles(state)  # 6
        state.mark_from_findings()
        resolve_names(state)  # 7
        state.mark_from_findings()
        combine_layers(state)  # 8
        resolve_contracts(state)  # 9
        state.mark_from_findings()
        self._edges_and_cells(state)  # 10
        compile_expressions(state)  # 11
        self._registered_checks(state)  # 12
        return build_product(state)  # 13, and the completed findings

    # --- pass 10 --------------------------------------------------------------------------------

    def _edges_and_cells(self, state: Compilation) -> None:
        for planned in state.whole_stages():
            stage = state.resolved_stage(planned)
            if stage.opens_session and stage.provider is not None:
                judged = judge_stage(
                    self.resolver,
                    stage,
                    stage.provider,
                    state.world_or_empty(),
                    state.inline_limit(planned),
                    self._cells_checks(),
                    lambda _p, _w: None,  # step 0 never fires in a compile (A5)
                )
            else:
                judged = StageJudgement()
                consumer = EdgeConsumer(
                    stage.address,
                    stage.decl.kind,
                    None,
                    state.inline_limit(planned),
                    provider_pointer(stage),
                )
                judge_needs(self.resolver, stage.needs, consumer, judged)
            for draft in judged.drafts:
                state.add(draft, step=10, subject=stage.address)
            planned.placements = {k: tuple(v) for k, v in judged.placements.items()}

    def _cells_checks(self) -> Sequence[CellsCheck]:
        return self.registries.cells_checks()

    def _registered_checks(self, state: Compilation) -> None:
        """Pass 12: every check of phase `compile`, in the order (owner, name), on the whole
        resolved graph."""
        checks = self.registries.compile_checks()
        if not checks:
            return
        graph = state.resolved_graph()
        for check in checks:
            for draft in check.run(graph, state.world_or_empty()):
                _own_code(check.name, check.codes, draft)
                state.add(draft, step=12)

    # --- check_stage_cells, for compile and `fit` -----------------------------------------------

    def check_stage_cells(
        self, stage: ResolvedStage, provider: Ref, world: CompileWorld
    ) -> StageCellsResult:
        """A5: one stage on one provider: its inputs, its outputs, the submit tool, the gated
        tool classes and every check of phase `cells`. For a provider other than the stage's
        own, step 0 judges the provider's catalog item as compile would judge its name."""
        self.registries.close()
        transfer = stage.environment.values.get("transfer.profile")
        inline: int | None = None
        if transfer is not None:
            item = item_of(world, Ref(str(transfer.value)))
            limit = item.body.get("inline_limit_bytes") if item is not None else None
            inline = limit if isinstance(limit, int) else None

        def name_refusal(ref: Ref, where: JsonPointer) -> DraftFinding | None:
            if world.catalog is None or ref == stage.provider:
                return None
            return draft_refusal(world, ref, where, ref)

        judged = judge_stage(
            self.resolver, stage, provider, world, inline, self._cells_checks(), name_refusal
        )
        findings = Findings()
        for draft in judged.drafts:
            findings.add(draft, step=10, subject=stage.address, as_list=self._list_of(draft.code))
        refusals, _, warnings = findings.complete(
            stage.document, self.registries.terms, lambda _w: (), locked=False
        )
        workable = {k: tuple(tuple(w) for w in v) for k, v in judged.workable.items()}
        placements = {k: tuple(v) for k, v in judged.placements.items()}
        return StageCellsResult(tuple(refusals), tuple(warnings), placements, workable)

    def check_forecast(
        self, result: CompileResult, forecast: object, world: CompileWorld
    ) -> ForecastFindings:
        """A12: every check of phase `forecast`, in the order (owner, name), on the forecast as
        data; each draft completed. It counts nothing itself."""
        self.registries.close()
        if result.resolved is None:
            return ForecastFindings((), ())
        findings = Findings()
        for check in self.registries.forecast_checks():
            for draft in check.run(result.resolved, forecast, world):
                _own_code(check.name, check.codes, draft)
                findings.add(draft, step=13, as_list=self._list_of(draft.code))
        refusals, _, warnings = findings.complete(
            result.resolved.document, self.registries.terms, lambda _w: (), locked=False
        )
        return ForecastFindings(tuple(refusals), tuple(warnings))

    # --- needs ----------------------------------------------------------------------------------

    def needs(
        self, document: bytes, world: CompileWorld, host: ResolvedStage | None = None
    ) -> Sequence[WorldNeed]:
        """What the document asks of the world that was never asked (A1, `needs`): every ref it
        writes and every ref the items already in the world name; a called workflow's own
        callees, until none is new; every provider it names, and with a host the host's; and for
        each registered check the keys its lookup returns. In `locked` mode, every exact ref of
        the lock whose body was not asked for. A name that came back as nothing is asked once."""
        self.registries.close()
        mode: CompileMode = "locked" if world.lock is not None else "draft"
        state = self._start(document, world, mode, host)
        if not isinstance(state, Compilation):
            return ()
        expand_entries(state)
        wanted: list[WorldNeed] = []
        named = named_refs(state)
        if world.lock is not None:
            for entry in world.lock.entries.values():
                if entry.exact not in world.asked:
                    wanted.append(WorldNeed("catalog_item", entry.exact))
        else:
            asked = world.catalog.resolved if world.catalog is not None else {}
            written = [ref for ref, _ in named]
            refs = [*written, *reached_refs(state, written)]
            for ref in refs:
                exact = asked.get(ref)
                for callee in _callees(world, exact):
                    if callee not in refs:
                        refs.append(callee)
            wanted += [WorldNeed("catalog_item", ref) for ref in refs if ref not in asked]
        providers = {
            str(ref).split("@", 1)[0] for ref, _ in named if str(ref).startswith("provider:")
        }
        if host is not None and host.provider is not None:
            providers.add(str(host.provider).split("@", 1)[0])
        wanted += [
            WorldNeed("provider", name)
            for name in sorted(providers)
            if name not in world.provider_table.cells
        ]
        for check in (*self.registries.checks("compile"), *self.registries.checks("cells")):
            got = world.lookups.get(check.name, {})
            for key in check.lookup_keys(state.document, world):
                if key not in got:
                    wanted.append(WorldNeed("lookup", None, check.name, key))
        seen: set[tuple[str, str | None, str | None, str | None]] = set()
        out = []
        for need in wanted:
            mark = (need.kind, need.ref, need.lookup, need.key)
            if mark not in seen:
                seen.add(mark)
                out.append(need)
        return tuple(out)

    # --- the registries, as the passes read them ------------------------------------------------

    def _schema(self, *, fragment: bool) -> Mapping[str, object]:
        """The one manifest schema (R-03-11); for a fragment, the schema of `workflow.stages`
        wrapped in an object with the one required key `stages` (A11)."""
        schema = dict(self.registries.manifest_schema())
        if not fragment:
            return schema
        defs = schema["$defs"]
        assert isinstance(defs, dict)
        stages = defs["workflow"]["properties"]["stages"]
        return {
            "$schema": schema["$schema"],
            "type": "object",
            "required": ["stages"],
            "additionalProperties": False,
            "properties": {"stages": stages},
            "$defs": defs,
        }

    def _kind_keys(self, kind: str) -> frozenset[str] | None:
        fragment = self.registries.fragment(kind)
        if fragment is None:
            return None
        properties = fragment.document.get("properties", {})
        return frozenset(properties) if isinstance(properties, Mapping) else frozenset()

    def _standard_names(self, kind: str) -> frozenset[str]:
        return frozenset(o.name for o in self.registries.standard_outputs(kind))

    def _list_of(self, code: str) -> Any:
        entry = self.registries.code(code)
        if entry is None:
            raise RegistryError(f"the code {code} is not registered")
        return entry.list


def _own_code(check: str, codes: Sequence[str], draft: DraftFinding) -> None:
    """A registered check that returns a code outside its own `codes` is a defect (7.3,
    invariant 6): the compiler raises and returns no result."""
    if draft.code not in codes:
        raise RegistryError(f"the check {check} returned {draft.code}, which its codes lack")


def _callees(world: CompileWorld, exact: Ref | None) -> list[Ref]:
    return [] if exact is None else calls_of(world, exact)


def _output_missing(key: str, kind: str, where: str) -> DraftFinding:
    what = f"Stage `{key}` of the kind `{kind}` declares no output."
    return DraftFinding(
        "OUTPUT_MISSING", None, join(where, "outputs"), what, "", Remedy("Declare an output.")
    )
