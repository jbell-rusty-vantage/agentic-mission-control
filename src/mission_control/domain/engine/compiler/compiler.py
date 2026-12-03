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

from mission_control.domain.engine.canonical_json import hash_bytes
from mission_control.domain.engine.compiler.accepted_names import (
    draft_refusal,
    read_stage_transfer_profile,
)
from mission_control.domain.engine.compiler.compile_state import Compilation
from mission_control.domain.engine.compiler.compile_types import (
    CompileMode,
    CompileResult,
    CompileWorld,
    ForecastFindings,
    ResolvedStage,
    StageCellsResult,
    ValidateResult,
    WorldNeed,
)
from mission_control.domain.engine.compiler.contracts.contract_resolver import ContractResolver
from mission_control.domain.engine.compiler.edges_and_cells import check_edges_and_cells
from mission_control.domain.engine.compiler.findings import DraftFinding, Findings
from mission_control.domain.engine.compiler.graph_passes import (
    check_structure,
    expand_entries,
)
from mission_control.domain.engine.compiler.layer_rules import combine_layers
from mission_control.domain.engine.compiler.manifest_parse import (
    check_schema,
    check_stage_fields,
    read_manifest,
    to_manifest,
    to_stages,
)
from mission_control.domain.engine.compiler.manifest_types import JsonPointer, Ref, drop_version
from mission_control.domain.engine.compiler.names_and_lock import (
    collect_named_refs,
    collect_reached_refs,
    read_calls,
    resolve_names,
)
from mission_control.domain.engine.compiler.product import build_product
from mission_control.domain.engine.compiler.registered_checks import (
    run_compile_checks,
    run_forecast_checks,
)
from mission_control.domain.engine.compiler.registry.compiler_registries import (
    CompilerRegistries,
    RegistryError,
)
from mission_control.domain.engine.compiler.resolve_contracts import (
    check_output_missing,
    resolve_contracts,
)
from mission_control.domain.engine.compiler.stage_cells import (
    judge_stage,
)
from mission_control.domain.engine.compiler.stage_expressions import compile_expressions
from mission_control.domain.engine.compiler.supply_links import check_supply_links
from mission_control.domain.engine.compiler.template_slots import check_slots
from mission_control.domain.engine.compiler.yaml_document import ParsedDocument
from mission_control.domain.engine.expressions import ExpressionEvaluator, ExpressionFunction

__all__ = ["Compiler", "RegistryError"]

# What `validate` cannot judge with no world, one line each (7.5; 9.4).
NOT_CHECKED = (
    "names (pass 7): what each catalog ref resolves to; whether it is admitted, runnable, active "
    "and granted; a cycle of `call` stages",
    "layers (pass 8): the layers, and the open item VALUE_MISSING for a provider, a model or the "
    "workflow's transfer profile",
    "contracts (pass 9): the output contracts over their contract profiles, the schema dialect, "
    "the checks' runners, and VALUE_MISSING for an output's form or schema",
    "cells (pass 10): each stage against its provider's cells: its inputs, its outputs and the "
    "registered checks of phase `cells`",
    "registered checks (pass 12, A12): the checks of phase `compile` and of phase `forecast`, and "
    "the forecast itself",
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
        check_structure(state)  # 2 to 6
        for stage in state.list_whole_stages():  # 9: only the test that needs the kind's fragment
            check_output_missing(state, stage)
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
        check_slots(state)
        schema = self._schema(fragment=host is not None)
        for draft in check_schema(parsed.value, schema, self._kind_keys):  # 1.3
            state.add(draft, step=1)
        if host is None:
            state.manifest = to_manifest(parsed.value)
            state.set_stages(state.manifest.workflow.stages, ("workflow", "stages"))
        else:
            state.set_stages(to_stages(parsed.value.get("stages")), ("stages",))
        paths = [s.path for s in state.stages]
        for draft in check_stage_fields(parsed.value, paths, self._standard_names):
            state.add(draft, step=1)
        return state

    def _run(self, state: Compilation) -> CompileResult:
        check_structure(state)  # 2 to 6
        resolve_names(state)  # 7
        state.mark_from_findings()
        combine_layers(state)  # 8
        resolve_contracts(state)  # 9
        check_supply_links(state)
        state.mark_from_findings()
        check_edges_and_cells(state)  # 10
        compile_expressions(state)  # 11
        run_compile_checks(state)  # 12
        return build_product(state)  # 13, and the completed findings

    # --- check_stage_cells, for compile and `fit` -----------------------------------------------

    def check_stage_cells(
        self, stage: ResolvedStage, provider: Ref, world: CompileWorld
    ) -> StageCellsResult:
        """A5: one stage on one provider: its inputs, its outputs, the submit tool, the gated
        tool classes and every check of phase `cells`. For a provider other than the stage's
        own, step 0 judges the provider's catalog item as compile would judge its name."""
        self.registries.close()
        profile = read_stage_transfer_profile(stage.environment, world)  # as compile reads it
        inline = None if profile is None else profile.inline_limit_bytes

        def name_refusal(ref: Ref, where: JsonPointer) -> DraftFinding | None:
            if world.catalog is None or ref == stage.provider:
                return None
            return draft_refusal(world, ref, where, ref)

        judged = judge_stage(
            self.resolver, stage, provider, world, inline, self.registries, name_refusal
        )
        findings = Findings()
        for draft in judged.drafts:
            findings.add(
                draft, step=10, subject=stage.address, as_list=self.registries.list_of(draft.code)
            )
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
        return run_forecast_checks(self.registries, result, forecast, world)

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
        written = [ref for ref, _ in collect_named_refs(state)]
        wanted = [
            *_list_catalog_needs(state, world, written),
            *_list_provider_needs(world, written, host),
            *_list_lookup_needs(self.registries, state, world),
        ]
        return tuple(dict.fromkeys(wanted))  # each need once, in the order first asked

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


def _list_catalog_needs(
    state: Compilation, world: CompileWorld, written: Sequence[Ref]
) -> list[WorldNeed]:
    """In `locked` mode, every exact ref of the lock whose body was not asked for; in `draft`
    mode, every ref written or reached that was not asked, with each called workflow's callees
    until none is new."""
    if world.lock is not None:
        return [
            WorldNeed("catalog_item", entry.exact)
            for entry in world.lock.entries.values()
            if entry.exact not in world.asked
        ]
    asked = world.catalog.resolved if world.catalog is not None else {}
    refs = [*written, *collect_reached_refs(state, written)]
    for ref in refs:  # grows as it goes: a callee's callees are read in turn
        for callee in _callees(world, asked.get(ref)):
            if callee not in refs:
                refs.append(callee)
    return [WorldNeed("catalog_item", ref) for ref in refs if ref not in asked]


def _list_provider_needs(
    world: CompileWorld, written: Sequence[Ref], host: ResolvedStage | None
) -> list[WorldNeed]:
    """Every provider the document names, and with a host the host's, whose row was not read."""
    providers = {drop_version(ref) for ref in written if str(ref).startswith("provider:")}
    if host is not None and host.provider is not None:
        providers.add(drop_version(host.provider))
    return [
        WorldNeed("provider", name)
        for name in sorted(providers)
        if name not in world.provider_table.cells
    ]


def _list_lookup_needs(
    registries: CompilerRegistries, state: Compilation, world: CompileWorld
) -> list[WorldNeed]:
    """For each registered check, of every phase, each key its lookup returns that was not read."""
    return [
        WorldNeed("lookup", None, check.name, key)
        for check in registries.all_checks()
        for key in check.lookup_keys(state.document, world)
        if key not in world.lookups.get(check.name, {})
    ]


def _callees(world: CompileWorld, exact: Ref | None) -> list[Ref]:
    return [] if exact is None else read_calls(world, exact)
