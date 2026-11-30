"""Pass 13, `product` (03, A8), and the end of every compile: the findings completed, and, when
nothing refused and nothing is open, the compiled graph `GraphIR`, the lock in `draft` mode and the
transfer table.

The graph holds exact refs throughout; the ref as the author wrote it stays in the lock.
`GraphIR.hash` is the hash of every other member in canonical form, which makes R-03-40 testable.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping

from mission_control.domain.engine.canonical_json import hash_canonical
from mission_control.domain.engine.compiler.compile_state import Compilation, PlannedStage
from mission_control.domain.engine.compiler.compile_types import (
    Address,
    CompileResult,
    EffectiveValue,
    GraphBinding,
    GraphIR,
    GraphRoute,
    GraphStage,
    LayerValues,
    Lock,
    ResolvedCheck,
    ResolvedOutputContract,
    TransferRow,
)
from mission_control.domain.engine.compiler.contracts.contract_resolver import narrow_promise
from mission_control.domain.engine.compiler.layer_rules import REF_SETTINGS
from mission_control.domain.engine.compiler.manifest_pointer import join
from mission_control.domain.engine.compiler.manifest_types import Ref


def build_product(state: Compilation) -> CompileResult:
    refusals, open_items, warnings = state.findings.complete(
        state.document_hash, state.registries.terms, state.order, locked=state.mode == "locked"
    )
    resolved = state.resolved_graph()
    if refusals or open_items:
        return CompileResult(
            tuple(refusals), tuple(open_items), tuple(warnings), resolved, None, None, ()
        )
    stages = [s for s in state.stages if s.first]
    graph_stages = {s.address: _graph_stage(state, s) for s in stages}
    ceilings: dict[str, int] = {}
    max_sessions = state.workflow_values.values.get("max_sessions")
    if max_sessions is not None and isinstance(max_sessions.value, int):
        ceilings["max_sessions"] = max_sessions.value
    fail_fast = state.workflow_values.values.get("fail_fast")
    members = {
        "manifest_version": state.manifest.manifest_version if state.manifest is not None else 1,
        "workflow_key": str(state.manifest.workflow.key) if state.manifest is not None else "",
        "stages": graph_stages,
        "order": tuple(s.address for s in stages),
        "programs": dict(state.workflow_programs),
        "fail_fast": bool(fail_fast.value) if fail_fast is not None else False,
        "ceilings": ceilings,
    }
    graph = GraphIR(hash=hash_canonical(members), **members)  # type: ignore[arg-type]
    lock = resolved.lock if state.mode == "draft" else None
    return CompileResult(
        tuple(refusals),
        (),
        tuple(warnings),
        resolved,
        graph,
        lock,
        tuple(_transfer_rows(state, stages)),
    )


def _exact(state: Compilation, ref: object) -> object:
    if isinstance(ref, str):
        entry = state.entries.get(Ref(ref))
        if entry is not None:
            return entry.exact
    return ref


def _environment(state: Compilation, values: LayerValues) -> LayerValues:
    out: dict[str, EffectiveValue] = {}
    for name, value in values.values.items():
        if name in REF_SETTINGS:
            value = dataclasses.replace(value, value=_exact(state, value.value))
        out[name] = value
    return LayerValues(out)


def _output(state: Compilation, output: ResolvedOutputContract) -> ResolvedOutputContract:
    schema = output.schema
    if schema is not None:
        schema = dataclasses.replace(schema, ref=Ref(str(_exact(state, schema.ref))))
    checks = tuple(
        ResolvedCheck(Ref(str(_exact(state, c.use))), c.hash, c.params, c.severity)
        for c in output.checks
    )
    profile = Ref(str(_exact(state, output.profile))) if output.profile is not None else None
    return dataclasses.replace(output, schema=schema, checks=checks, profile=profile)


def _addresses(state: Compilation, keys: object) -> tuple[Address, ...]:
    out = []
    for key in keys if isinstance(keys, list | tuple) else ():
        stage = state.find_first_stage(str(key))
        if stage is not None:
            out.append(stage.address)
    return tuple(out)


def _graph_stage(state: Compilation, stage: PlannedStage) -> GraphStage:
    decl = stage.decl
    values = stage.environment.values
    attempts = values.get("attempts")
    when = stage.programs.get(join(stage.where, "when"))
    routes = []
    for r, route in enumerate(decl.routes):
        branches = []
        for b, branch in enumerate(route.branches):
            program = stage.programs[join(stage.where, "routes", r, "branches", b, "when")]
            branches.append((program, _addresses(state, branch.release)))
        routes.append(GraphRoute(route.mode, tuple(branches), _addresses(state, route.else_)))
    bindings = []
    for need in stage.needs:
        placements = stage.placements.get(need.binding, ())
        bindings.append(
            GraphBinding(
                need.binding,
                need.binding_form,
                tuple(s.source for s in need.sources),
                need.select,
                need.required,
                tuple(placements) if stage.opens_session else tuple(None for _ in placements),
            )
        )
    outputs = stage.outputs.outputs.values() if stage.outputs is not None else ()
    base_programs = {join(stage.where, "when")} | {
        join(stage.where, "routes", r, "branches", b, "when")
        for r, route in enumerate(decl.routes)
        for b in range(len(route.branches))
    }
    return GraphStage(
        address=stage.address,
        kind=decl.kind,
        kind_fields=dict(decl.kind_fields),
        environment=_environment(state, stage.environment),
        expanded_from=stage.expanded_from,
        join=decl.join if decl.join is not None else "all",
        incoming=tuple(e for e in state.edges if e.target == stage.address),
        bindings=tuple(bindings),
        when=when,
        routes=tuple(routes),
        attempts=int(attempts.value)
        if attempts is not None and isinstance(attempts.value, int)
        else 1,
        on_reject=_outcome(decl.on_reject),
        on_fail=_outcome(decl.on_fail),
        outputs=tuple(_output(state, o) for o in outputs),
        programs={k: v for k, v in stage.programs.items() if k not in base_programs},
        children=tuple(s.address for s in state.stages if s.first and s.container == stage.address),
    )


def _outcome(value: object) -> str | Mapping[str, str] | None:
    if isinstance(value, str):
        return value
    if isinstance(value, Mapping):
        return {str(k): str(v) for k, v in value.items()}
    return None


def _transfer_rows(state: Compilation, stages: list[PlannedStage]) -> list[TransferRow]:
    """One row for each source of a `from` or `from_any` binding, and one for a `collect` (A8
    step 4)."""
    rows: list[TransferRow] = []
    for stage in stages:
        for need in stage.needs:
            planned = stage.placements.get(need.binding, ())
            if need.binding_form == "collect":
                sizes = [s.promise.max_bytes for s in need.sources if s.promise is not None]
                total = sum(x for x in sizes if x is not None)
                placement = planned[0] if planned else None
                members = ",".join(s.source for s in need.sources)
                rows.append(
                    TransferRow(
                        stage.address, need.binding, members, "collection", total, placement
                    )
                )
                continue
            for i, source in enumerate(need.sources):
                if source.promise is None:
                    continue
                placement = planned[i] if i < len(planned) else None
                form = source.promise.form
                if need.select is not None and source.promise.schema is not None:
                    form = narrow_promise(source.promise, need.select).form
                rows.append(
                    TransferRow(
                        stage.address,
                        need.binding,
                        source.source,
                        form,
                        source.promise.max_bytes or 0,
                        placement,
                    )
                )
    return rows


__all__ = ["Lock", "build_product"]
