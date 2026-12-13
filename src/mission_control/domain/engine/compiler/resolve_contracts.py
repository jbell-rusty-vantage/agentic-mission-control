"""Pass 9, `contracts` (03, A1 and A4): the workflow's inputs' promises, each whole stage's output
contracts with its kind's standard outputs, `OUTPUT_MISSING`, and each binding's `Need` with the
promise of each of its sources (A5's table).
"""

from __future__ import annotations

from dataclasses import replace
from typing import Literal

from mission_control.domain.engine.compiler.compile_state import (
    CLOSED_BODIES,
    Compilation,
    PlannedStage,
)
from mission_control.domain.engine.compiler.compile_types import (
    Address,
    BindingForm,
    Need,
    NeedSource,
    ResolvedOutputContract,
    ResolvedOutputs,
    StageAt,
)
from mission_control.domain.engine.compiler.findings import DraftFinding, Remedy
from mission_control.domain.engine.compiler.graph_passes import Source, list_sources
from mission_control.domain.engine.compiler.manifest_pointer import join
from mission_control.domain.engine.compiler.refusal_texts import (
    LOOSENED_WHY,
)


def check_output_missing(state: Compilation, stage: PlannedStage) -> None:
    """A4 step 5: a stage of a kind whose fragment has `needs_output` and that declares no output
    is the open item OUTPUT_MISSING; `validate` runs this test too (A1)."""
    fragment = state.registries.fragment(stage.decl.kind)
    if fragment is None or not fragment.needs_output or stage.decl.outputs:
        return
    what = f"Stage `{stage.decl.key}` of the kind `{stage.decl.kind}` declares no output."
    where = join(stage.where, "outputs")
    state.add(
        DraftFinding("OUTPUT_MISSING", None, where, what, "", Remedy("Declare an output.")), step=9
    )


def resolve_contracts(state: Compilation) -> None:
    transfer = state.transfer_profile(None)
    if state.host is not None:
        state.inputs = _host_inputs(state)
    elif state.manifest is not None:
        inputs = [i for i in state.manifest.workflow.inputs if state.input_whole(i.name)]
        state.inputs = state.resolver.resolve_inputs(inputs, transfer, state.items)
        # A previous-line input inherits the media type of its declared export.
        exports = state.manifest.workflow.owned.get("exports")
        if isinstance(exports, list):
            by_name = {
                e["name"]: e
                for e in exports
                if isinstance(e, dict) and isinstance(e.get("name"), str)
            }
            promises = dict(state.inputs.outputs)
            for given in inputs:
                if given.from_ and given.from_.startswith("previous.") and given.name in promises:
                    row = by_name.get(given.from_.removeprefix("previous."), {})
                    if row.get("form") == promises[given.name].form and isinstance(
                        row.get("media_type"), str
                    ):
                        promises[given.name] = replace(
                            promises[given.name], media_type=row["media_type"]
                        )
            state.inputs = replace(state.inputs, outputs=promises)
        for draft in state.inputs.findings:
            state.add(draft, step=9)
    for stage in state.stages:
        if not (stage.whole and stage.first):
            continue
        check_output_missing(state, stage)  # step 5
        skip = state.list_outputs_not_whole(stage)
        at = StageAt(stage.address, stage.where, skip)
        stage_transfer = state.transfer_profile(stage)
        resolved = state.resolver.resolve_outputs(stage.decl, at, stage_transfer, state.items)
        for draft in resolved.findings:
            state.add(draft, step=9, subject=stage.address)
        outputs = dict(resolved.outputs)
        for standard in state.registries.standard_outputs(stage.decl.kind):
            set_by = dict(standard.set_by)
            size = standard.max_bytes
            if size is None and stage_transfer is not None:
                size, set_by["max_bytes"] = stage_transfer.inline_limit_bytes, "transfer_profile"
            outputs[standard.name] = replace(
                standard, stage=stage.address, max_bytes=size, set_by=set_by, standard=True
            )
        stage.outputs = ResolvedOutputs(stage.address, outputs, resolved.findings)
        _digest_loosened(state, stage)
    from mission_control.domain.engine.compiler.map_contracts import map_projections

    state.mark_from_findings()
    # A nested loop can supply a parent's export; resolve their contracts inside-out.
    for holder in reversed(state.stages):
        if (
            holder.decl.kind == "map"
            and holder.outputs
            and state.registries.fragment("map") is not None
        ):
            holder.outputs = replace(
                holder.outputs, outputs={**holder.outputs.outputs, **map_projections(state, holder)}
            )
        if holder.decl.kind in {"call", "knowledge"} and holder.outputs:
            fragment = state.registries.fragment(holder.decl.kind)
            if fragment and fragment.owner in {"12-kinds-of-stage", "23-knowledge-services-seam"}:
                holder.outputs = replace(
                    holder.outputs,
                    outputs={
                        name: replace(contract, stage=holder.address)
                        for name, contract in fragment.promises(holder.decl, state.world).items()
                    },
                )
        if holder.decl.kind == "subgraph" and holder.outputs and "body" in holder.decl.kind_fields:
            holder.outputs = replace(
                holder.outputs, outputs=_loop_bindings(state, holder, "exports")
            )
        if holder.decl.kind == "loop" and holder.outputs and state.registries.fragment("loop"):
            exports = _loop_bindings(state, holder, "exports")
            _loop_bindings(state, holder, "carry")
            for consumer in state.stages:
                for binding in consumer.decl.inputs:
                    for source in list_sources(consumer, binding):
                        if source.form != "output" or not source.rest.startswith("history."):
                            continue
                        origin = exports.get(source.rest.removeprefix("history."))
                        producer, visible = state.find_stage(source.stage, consumer)
                        if origin and producer is holder and visible:
                            exports[source.rest] = replace(
                                origin,
                                name=source.rest,
                                form="collection",
                                schema=None,
                                media_type="application/json",
                                max_bytes=None,
                                facts=(),
                                checks=(),
                            )
            holder.outputs = replace(holder.outputs, outputs=exports)
    for stage in state.stages:
        if stage.whole and stage.first:
            stage.needs = tuple(_needs(state, stage))


def _loop_bindings(
    state: Compilation, holder: PlannedStage, group: Literal["carry", "exports"]
) -> dict[str, ResolvedOutputContract]:
    from mission_control.domain.engine.compiler.loop_contracts import loop_pairs

    found = {}
    for index, (name, source) in enumerate(loop_pairs(holder.decl.kind_fields, group)):
        child, _, output = source.partition(".")
        producer = state.find_stage_by_address(Address(f"{holder.address}/{child}"))
        original = producer.outputs.outputs.get(output) if producer and producer.outputs else None
        if original is None or name in found:
            state.add(
                DraftFinding(
                    "REF_UNRESOLVED",
                    "fragment_reference",
                    join(holder.where, group, index),
                    f"The loop cannot bind a unique {name} from {source}.",
                    "Loop pairs name distinct outputs from immediate body stages.",
                    Remedy("Choose a declared body output and give it a unique name."),
                ),
                step=9,
                subject=holder.address,
            )
            continue
        found[name] = replace(original, stage=holder.address, name=name)
    return found


def _digest_loosened(state: Compilation, stage: PlannedStage) -> None:
    """`digest` is 13's: an author's digest that 13's fragment says loosens the contract
    profile's is PROFILE_LOOSENED, `digest` (A4's table). A fragment says it through `loosens`."""

    for output in stage.decl.outputs:
        item = state.items.get(output.profile) if output.profile is not None else None
        fields = item.body.get("fields") if item is not None else None
        theirs = fields.get("digest") if isinstance(fields, dict) else None
        if output.digest is None or theirs is None:
            continue
        for fragment in state.registries.fragments():
            if fragment.loosens("digest", output.digest, theirs):
                where = join(stage.where, "outputs", output.name, "digest")
                what = f"The output `{output.name}` writes a `digest` that loosens its profile's."
                why = LOOSENED_WHY
                text = "Keep the contract profile's `digest`, or tighten it."
                state.add(
                    DraftFinding("PROFILE_LOOSENED", "digest", where, what, why, Remedy(text)),
                    step=9,
                    subject=stage.address,
                )
                break


def _host_inputs(state: Compilation) -> ResolvedOutputs:
    """A fragment's inputs are its host stage's bindings, whose promises are the host's needs'
    (A11; O-03-29)."""
    assert state.host is not None
    outputs: dict[str, ResolvedOutputContract] = {}
    for need in state.host.needs:
        promise = next((s.promise for s in need.sources if s.promise is not None), None)
        if promise is not None:
            outputs[need.binding] = promise
    return ResolvedOutputs(state.host.address, outputs, ())


def _need_promise(holder: PlannedStage, name: str) -> ResolvedOutputContract | None:
    for need in holder.needs:
        if need.binding == name:
            return next((s.promise for s in need.sources if s.promise is not None), None)
    return None


def _promise(
    state: Compilation, stage: PlannedStage, source: Source
) -> ResolvedOutputContract | None:
    if source.text == "navigation" and stage.decl.kind == "agent":
        from mission_control.domain.engine.compiler.map_contracts import generated

        return replace(generated(stage, "model_files", "file", 65536), media_type="text/plain")
    if source.form == "input":
        holder = state.enclosing(stage, *CLOSED_BODIES)
        if holder is not None:  # a subgraph body's inputs: the subgraph's own bindings
            return _need_promise(holder, source.rest)
        if state.inputs is None:
            return None
        return state.inputs.outputs.get(source.rest)
    if source.form == "selector" and source.text.split(".", 1)[0] in ("item", "carry"):
        word = source.text.split(".", 1)[0]
        holder = state.enclosing(stage, "map" if word == "item" else "loop")
        fragment = state.registries.fragment(holder.decl.kind) if holder is not None else None
        if holder is None or fragment is None:
            return None
        if source.text == "item" and fragment.owner == "12-kinds-of-stage":
            from mission_control.domain.engine.compiler.map_contracts import item_promise

            return item_promise(state, holder)
        if word == "carry":
            return _loop_bindings(state, holder, "carry").get(source.rest)
        return fragment.promises(holder.decl, state.world).get(source.text)
    if source.form != "output":
        return None
    producer, in_scope = state.find_stage(source.stage, stage)
    if producer is None or not in_scope or not producer.whole or producer.outputs is None:
        return None
    promise = producer.outputs.outputs.get(source.rest)
    if promise is not None:
        return promise
    fragment = state.registries.fragment(producer.decl.kind)
    if fragment is not None:
        return fragment.promises(producer.decl, state.world).get(source.rest)
    return None


def _needs(state: Compilation, stage: PlannedStage) -> list[Need]:
    needs: list[Need] = []
    for binding in stage.decl.inputs:
        if not state.binding_whole(stage, binding.name):
            continue
        form: BindingForm = (
            "from" if binding.from_ is not None else "from_any" if binding.from_any else "collect"
        )
        sources = [
            NeedSource(s.text, _promise(state, stage, s)) for s in list_sources(stage, binding)
        ]
        decl = binding.needs
        if binding.from_ == "knowledge":
            from mission_control.domain.engine.compiler.knowledge_contracts import installed
            from mission_control.domain.engine.compiler.map_contracts import generated

            catalog = installed(state.registries)
            offered = catalog.offers.get(str(binding.owned.get("query"))) if catalog else None
            if offered:
                out = offered["output"]
                sources = [
                    NeedSource(
                        "knowledge",
                        replace(
                            generated(stage, out["name"], "text", out["maxBytes"]),
                            media_type="text/plain",
                            standard=False,
                        ),
                    )
                ]
        needs.append(
            Need(
                consumer=stage.address,
                binding=binding.name,
                where=(
                    join(stage.where, "inputs", binding.name)
                    if stage.expanded_from is None
                    else stage.where
                ),
                binding_form=form,
                sources=tuple(sources),
                select=binding.select,
                fields=tuple(decl.fields) if decl is not None else (),
                form=decl.form if decl is not None else None,
                facts=tuple(decl.facts) if decl is not None else (),
                max_bytes=decl.max_bytes if decl is not None else None,
                opened=decl.opened if decl is not None else None,
                all_pages=decl.all_pages if decl is not None else None,
                registered_by=decl.registered_by if decl is not None else None,
                sections=tuple(decl.sections) if decl is not None else (),
                placement=binding.placement,
                required=True if binding.required is None else binding.required,
            )
        )
    return needs


__all__ = ["check_output_missing", "resolve_contracts"]
