"""Pass 13, `product` (03, A8), and the end of every compile: the findings completed, and, when
nothing refused and nothing is open, the compiled graph `GraphIR`, the lock in `draft` mode and the
transfer table.

The graph holds exact refs throughout: at every pointer a name is written (the base schema's
names, each `catalog_item` reference a fragment declares, a profile layer's key, a `call` stage's
callee), in a stage's own fields and in every effective value; the ref as the author wrote it
stays in the lock.
`GraphIR.hash` is the hash of every other member in canonical form, which makes R-03-40 testable.
"""

from __future__ import annotations

import copy
import dataclasses
from collections.abc import Mapping
from decimal import Decimal

from mission_control.domain.engine.canonical_json import hash_canonical
from mission_control.domain.engine.compiler.compile_state import Compilation, PlannedStage
from mission_control.domain.engine.compiler.compile_types import (
    Address,
    CompileResult,
    GraphBinding,
    GraphExport,
    GraphIR,
    GraphRoute,
    GraphStage,
    LayerValues,
    Lock,
    ResolvedCheck,
    ResolvedOutputContract,
    TransferRow,
    WorkflowInputType,
)
from mission_control.domain.engine.compiler.contracts.contract_resolver import narrow_promise
from mission_control.domain.engine.compiler.export_targets import route as publication_route
from mission_control.domain.engine.compiler.export_targets import sealed_publication, target_name
from mission_control.domain.engine.compiler.manifest_pointer import (
    PointerError,
    find_path,
    join,
    walk_path,
)
from mission_control.domain.engine.compiler.manifest_types import Ref
from mission_control.domain.engine.compiler.names_and_lock import collect_named_refs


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
    exact_document = _write_exact_document(state)
    graph_stages = {s.address: _graph_stage(state, s, exact_document) for s in stages}
    ceilings: dict[str, int] = {}
    max_sessions = state.workflow_values.values.get("max_sessions")
    if max_sessions is not None and isinstance(max_sessions.value, int):
        ceilings["max_sessions"] = max_sessions.value
    fail_fast = state.workflow_values.values.get("fail_fast")
    if state.manifest and state.manifest.workflow.environment:
        budget = state.manifest.workflow.environment.budget
        if budget and isinstance(budget.get("money"), Mapping):
            money = budget["money"]
            assert isinstance(money, Mapping)
            storage = budget.get("stored_bytes")
            if isinstance(storage, Mapping):
                ceilings["stored_bytes_maximum"] = int(storage["maximum"])
                if "warn" in storage:
                    ceilings["stored_bytes_warn"] = int(storage["warn"])
            ceilings["run_usd_micros"] = int(Decimal(str(money["maximum"])) * 1_000_000)
    members = {
        "manifest_version": state.manifest.manifest_version if state.manifest is not None else 1,
        "workflow_key": str(state.manifest.workflow.key) if state.manifest is not None else "",
        "stages": graph_stages,
        "order": tuple(s.address for s in stages),
        "programs": dict(state.workflow_programs),
        "fail_fast": bool(fail_fast.value) if fail_fast is not None else False,
        "ceilings": ceilings,
    }
    if state.manifest:
        exports = state.manifest.workflow.owned.get("exports")
        if isinstance(exports, list) and exports:
            members["exports"] = tuple(
                GraphExport(
                    row["name"],
                    Address(row["from"].partition(".")[0]),
                    row["from"].partition(".")[2],
                    row["form"],
                    row.get("required", True),
                    tuple(Address(guard) for guard in row.get("after", ())),
                    tuple(
                        sealed_publication(
                            state.world,
                            item,
                            state.entries[
                                Ref(publication_route(state.world, target_name(item))["effect"])
                            ].hash,
                        )
                        for item in row.get("publish", ())
                    ),
                )
                for row in exports
            )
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
    """The exact ref the lock holds for a ref as written; a list of refs, each; else the value."""
    if isinstance(ref, list | tuple):
        return type(ref)(_exact(state, item) for item in ref)
    if isinstance(ref, str):
        entry = state.entries.get(Ref(ref))
        if entry is not None:
            return entry.exact
    return ref


def _write_exact_document(state: Compilation) -> object:
    """The document with the exact ref at every pointer a name is written (A8 step 5)."""
    document = copy.deepcopy(state.document)
    for written, where in collect_named_refs(state):
        entry = state.entries.get(written)
        if entry is None:
            continue
        try:
            path = find_path(document, where)
        except PointerError:  # an expanded stage's entry: its fields are not the document's
            continue
        parent = walk_path(document, path[:-1])
        if not path or not isinstance(parent, dict | list):
            continue
        key = path[-1]
        node = parent[key]  # type: ignore[index]
        if node == written:
            parent[key] = entry.exact  # type: ignore[index]
        elif isinstance(node, list):
            parent[key] = [entry.exact if v == written else v for v in node]  # type: ignore[index]
    return document


def _kind_fields(stage: PlannedStage, exact_document: object) -> dict[str, object]:
    """The stage's own fields as the exact document holds them; an expanded stage's as its
    expansion wrote them."""
    entry = walk_path(exact_document, stage.path) if stage.expanded_from is None else None
    if not isinstance(entry, Mapping):
        return dict(stage.decl.kind_fields)
    return {name: entry.get(name, value) for name, value in stage.decl.kind_fields.items()}


def _environment(state: Compilation, values: LayerValues) -> LayerValues:
    """Every effective value with the exact ref for each ref it holds: `provider`, `model`,
    `transfer.profile` and every ref-valued setting a fragment declares."""
    return LayerValues(
        {
            name: dataclasses.replace(value, value=_exact(state, value.value))
            for name, value in values.values.items()
        }
    )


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


def _graph_stage(state: Compilation, stage: PlannedStage, exact_document: object) -> GraphStage:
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
    requirements = {str(binding.name): binding.needs for binding in decl.inputs if binding.needs}
    for need in stage.needs:
        placements = stage.placements.get(need.binding, ())
        input_types = {}
        if stage.opens_session:
            for source in need.sources:
                promise = source.promise
                if promise and source.source.startswith("inputs."):
                    input_types[source.source.removeprefix("inputs.")] = WorkflowInputType(
                        promise.form,
                        str(_exact(state, promise.schema.ref)) if promise.schema else None,
                    )
        bindings.append(
            GraphBinding(
                need.binding,
                need.binding_form,
                tuple(
                    "inputs.@ks:" + need.binding if s.source == "knowledge" else s.source
                    for s in need.sources
                ),
                need.select,
                need.required,
                tuple(placements) if stage.opens_session else tuple(None for _ in placements),
                requirements.get(need.binding) if stage.opens_session else None,
                input_types,
            )
        )
    outputs = stage.outputs.outputs.values() if stage.outputs is not None else ()
    base_programs = {join(stage.where, "when")} | {
        join(stage.where, "routes", r, "branches", b, "when")
        for r, route in enumerate(decl.routes)
        for b in range(len(route.branches))
    }
    kind_fields = _kind_fields(stage, exact_document)
    from mission_control.domain.engine.compiler.knowledge_contracts import installed

    catalog = installed(state.registries)
    if catalog and (scope := catalog.spec(decl)):
        kind_fields["knowledge_scope"] = scope
    if decl.kind == "checkpoint" and state.manifest:
        inherited = state.manifest.workflow.owned
        for key in ("reviewers", "second_person"):
            if key in inherited:
                kind_fields.setdefault(key, inherited[key])
        if inherited.get("second_person") is True:
            kind_fields["second_person"] = True
    return GraphStage(
        address=stage.address,
        kind=decl.kind,
        kind_fields=kind_fields,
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
        serves=tuple(decl.serves),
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
