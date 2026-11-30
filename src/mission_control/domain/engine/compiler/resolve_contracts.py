"""Pass 9, `contracts` (03, A1 and A4): the workflow's inputs' promises, each whole stage's output
contracts with its kind's standard outputs, `OUTPUT_MISSING`, and each binding's `Need` with the
promise of each of its sources (A5's table).
"""

from __future__ import annotations

from dataclasses import replace

from mission_control.domain.engine.compiler.compile_state import (
    CLOSED_BODIES,
    Compilation,
    PlannedStage,
)
from mission_control.domain.engine.compiler.compile_types import (
    BindingForm,
    Need,
    NeedSource,
    ResolvedOutputContract,
    ResolvedOutputs,
    StageAt,
    TransferProfile,
)
from mission_control.domain.engine.compiler.findings import DraftFinding, Remedy
from mission_control.domain.engine.compiler.graph_passes import Source, list_sources
from mission_control.domain.engine.compiler.manifest_pointer import join
from mission_control.domain.engine.compiler.refusal_texts import (
    LOOSENED_WHY,
)
from mission_control.domain.engine.compiler.typed_views import view_transfer_profile


def read_transfer_profile(state: Compilation, stage: PlannedStage | None) -> TransferProfile | None:
    return view_transfer_profile(state.transfer_item(stage))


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
    transfer = read_transfer_profile(state, None)
    if state.host is not None:
        state.inputs = _host_inputs(state)
    elif state.manifest is not None:
        inputs = [i for i in state.manifest.workflow.inputs if i.name not in state.inputs_not_whole]
        state.inputs = state.resolver.resolve_inputs(inputs, transfer, state.items)
        for draft in state.inputs.findings:
            state.add(draft, step=9)
    for stage in state.stages:
        if not (stage.whole and stage.first):
            continue
        check_output_missing(state, stage)  # step 5
        skip = frozenset(name for a, name in state.outputs_not_whole if a == stage.address)
        at = StageAt(stage.address, stage.where, skip)
        stage_transfer = read_transfer_profile(state, stage)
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
    state.mark_from_findings()
    for stage in state.stages:
        if stage.whole and stage.first:
            stage.needs = tuple(_needs(state, stage))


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


def _closed_holder(state: Compilation, stage: PlannedStage) -> PlannedStage | None:
    current = stage.container
    while current:
        holder = state.stage_at(current)
        if holder is None:
            return None
        if holder.decl.kind in CLOSED_BODIES:
            return holder
        current = holder.container
    return None


def _need_promise(holder: PlannedStage, name: str) -> ResolvedOutputContract | None:
    for need in holder.needs:
        if need.binding == name:
            return next((s.promise for s in need.sources if s.promise is not None), None)
    return None


def _promise(
    state: Compilation, stage: PlannedStage, source: Source
) -> ResolvedOutputContract | None:
    if source.form == "input":
        holder = _closed_holder(state, stage)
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
        if (stage.address, binding.name) in state.bindings_not_whole:
            continue
        form: BindingForm = (
            "from" if binding.from_ is not None else "from_any" if binding.from_any else "collect"
        )
        sources = [
            NeedSource(s.text, _promise(state, stage, s)) for s in list_sources(stage, binding)
        ]
        decl = binding.needs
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
                placement=binding.placement,
                required=True if binding.required is None else binding.required,
            )
        )
    return needs


__all__ = ["check_output_missing", "read_transfer_profile", "resolve_contracts"]
