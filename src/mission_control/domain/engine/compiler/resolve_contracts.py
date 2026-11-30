"""Pass 9, `contracts` (03, A1 and A4): the workflow's inputs' promises, each whole stage's output
contracts with its kind's standard outputs, `OUTPUT_MISSING`, and each binding's `Need` with the
promise of each of its sources (A5's table).
"""

from __future__ import annotations

from dataclasses import replace

from mission_control.domain.engine.compiler.compile_state import Compilation, PlannedStage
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
from mission_control.domain.engine.compiler.graph_passes import Source, sources_of
from mission_control.domain.engine.compiler.manifest_pointer import join
from mission_control.domain.engine.compiler.manifest_types import Ref


def transfer_profile(state: Compilation, stage: PlannedStage | None) -> TransferProfile | None:
    item = state.transfer_item(stage)
    if item is None:
        return None
    body = item.body
    limits = [
        body.get(k)
        for k in ("inline_limit_bytes", "largest_digest_bytes", "largest_index_line_bytes")
    ]
    numbers = [v for v in limits if isinstance(v, int)]
    if len(numbers) != len(limits):
        return None
    inline, digest, line = numbers
    return TransferProfile(item.ref, item.hash, inline, digest, line)


def resolve_contracts(state: Compilation) -> None:
    transfer = transfer_profile(state, None)
    if state.host is not None:
        state.inputs = _host_inputs(state)
    elif state.manifest is not None:
        inputs = [i for i in state.manifest.workflow.inputs if i.name not in state.inputs_not_whole]
        state.inputs = state.resolver.resolve_inputs(inputs, transfer, state.items)
        for draft in state.inputs.findings:
            state.add(draft, step=9)
    for index, stage in enumerate(state.stages):
        if not (stage.whole and stage.first):
            continue
        fragment = state.registries.fragment(stage.decl.kind)
        if fragment is not None and fragment.needs_output and not stage.decl.outputs:  # step 5
            what = f"Stage `{stage.decl.key}` of the kind `{stage.decl.kind}` declares no output."
            where = join(stage.where, "outputs")
            state.add(
                DraftFinding("OUTPUT_MISSING", None, where, what, "", Remedy("Declare an output.")),
                step=9,
            )
        skip = frozenset(name for i, name in state.outputs_not_whole if i == index)
        at = StageAt(stage.address, stage.where, skip)
        stage_transfer = transfer_profile(state, stage)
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
    state.mark_from_findings()
    for index, stage in enumerate(state.stages):
        if stage.whole and stage.first:
            stage.needs = tuple(_needs(state, index, stage))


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


def _promise(state: Compilation, source: Source) -> ResolvedOutputContract | None:
    if source.form == "input":
        if state.inputs is None:
            return None
        return state.inputs.outputs.get(source.rest)
    if source.form != "output":
        return None
    producer = state.first_stage(source.stage)
    if producer is None or not producer.whole or producer.outputs is None:
        return None
    promise = producer.outputs.outputs.get(source.rest)
    if promise is not None:
        return promise
    fragment = state.registries.fragment(producer.decl.kind)
    if fragment is not None:
        return fragment.promises(producer.decl, state.world).get(source.rest)
    return None


def _needs(state: Compilation, index: int, stage: PlannedStage) -> list[Need]:
    needs: list[Need] = []
    for binding in stage.decl.inputs:
        if (index, binding.name) in state.bindings_not_whole:
            continue
        form: BindingForm = (
            "from" if binding.from_ is not None else "from_any" if binding.from_any else "collect"
        )
        sources = [NeedSource(s.text, _promise(state, s)) for s in sources_of(stage, binding)]
        decl = binding.needs
        needs.append(
            Need(
                consumer=stage.address,
                binding=binding.name,
                where=join(stage.where, "inputs", binding.name),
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


__all__ = ["Ref", "resolve_contracts", "transfer_profile"]
