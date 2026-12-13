"""Seal an admitted unit's input references from the decided view (05 Â§7.5)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace

from mission_control.domain.engine.canonical_json import Hash, hash_canonical, write_canonical
from mission_control.domain.engine.compiler.compile_types import (
    Address,
    BindingForm,
    GraphBinding,
    GraphStage,
)
from mission_control.domain.engine.compiler.manifest_types import JsonPointer, NeedDecl
from mission_control.domain.engine.engine_errors import PlanError
from mission_control.domain.engine.scheduler.activation import Incoming, bind, binding_source
from mission_control.domain.engine.scheduler.decisions import Admit
from mission_control.domain.engine.scheduler.state import AcceptedHeadView


@dataclass(frozen=True)
class InputContract:
    """The receiver's obligation and the selected producer's public type, without its body."""

    required: bool
    form: str | None = None
    schema: str | None = None
    profile: str | None = None
    content_type: str | None = None


@dataclass(frozen=True)
class PlanSource:
    binding_source: str
    unit: Address | None
    status: str | None
    output: str
    hash: Hash | None
    size: int | None
    media_type: str | None
    placement: str | None
    revision_id: str | None = field(
        default=None, metadata={"canonical_default": True, "omit_default": True}
    )
    revision: int | None = field(
        default=None, metadata={"canonical_default": True, "omit_default": True}
    )
    source_attempt: int | None = field(
        default=None, metadata={"canonical_default": True, "omit_default": True}
    )
    source_run: str | None = field(
        default=None, metadata={"canonical_default": True, "omit_default": True}
    )
    terminal_position: int | None = field(
        default=None, metadata={"canonical_default": True, "omit_default": True}
    )
    contract: InputContract | None = field(
        default=None, metadata={"canonical_default": True, "omit_default": True}
    )


@dataclass(frozen=True)
class PlanEntry:
    binding: str
    form: BindingForm
    select: JsonPointer | None
    sources: tuple[PlanSource, ...]
    needs: NeedDecl | None = field(
        default=None, metadata={"canonical_default": True, "omit_default": True}
    )


@dataclass(frozen=True)
class WorkspaceSource:
    address: Address
    attempt: int
    session: int
    digest: Hash


@dataclass(frozen=True)
class LoopRound:
    iteration: int
    cap: int
    mode: str
    logical_session: str
    previous: Mapping[str, object]
    origins: tuple[WorkspaceSource, ...]


@dataclass(frozen=True)
class HandoffGrant:
    recipient: str
    sources: tuple[str, ...]
    max_entries: int
    max_bytes: int
    brief: str = field(default="", metadata={"canonical_default": True, "omit_default": True})


@dataclass(frozen=True)
class SealedPlan:
    address: Address
    attempt: int
    entries: tuple[PlanEntry, ...]
    hash: Hash
    verified_delivery: bool = field(
        default=False, metadata={"canonical_default": True, "omit_default": True}
    )
    handoff: HandoffGrant | None = field(
        default=None, metadata={"canonical_default": True, "omit_default": True}
    )
    handoff_checks: Mapping[str, tuple[str, ...]] | None = field(
        default=None, metadata={"canonical_default": True, "omit_default": True}
    )
    collect_workspace: bool = field(
        default=False, metadata={"canonical_default": True, "omit_default": True}
    )
    workspace_source: WorkspaceSource | None = field(
        default=None, metadata={"canonical_default": True, "omit_default": True}
    )
    standard_outputs: tuple[str, ...] = field(
        default=(), metadata={"canonical_default": True, "omit_default": True}
    )
    map_members: tuple[Mapping[str, object], ...] | None = field(
        default=None, metadata={"canonical_default": True, "omit_default": True}
    )
    map_projections: Mapping[str, str] | None = field(
        default=None, metadata={"canonical_default": True, "omit_default": True}
    )
    loop_selection: Mapping[str, object] | None = field(
        default=None, metadata={"canonical_default": True, "omit_default": True}
    )
    loop_history: Sequence[Mapping[str, object]] | None = field(
        default=None, metadata={"canonical_default": True, "omit_default": True}
    )
    subgraph_exports: Mapping[str, object] | None = field(
        default=None, metadata={"canonical_default": True, "omit_default": True}
    )
    subgraph_contracts: Sequence[Mapping[str, object]] | None = field(
        default=None, metadata={"canonical_default": True, "omit_default": True}
    )
    fragment_hosts: Mapping[str, Mapping[str, Hash]] | None = field(
        default=None, metadata={"canonical_default": True, "omit_default": True}
    )
    map_collections: tuple[str, ...] = field(
        default=(), metadata={"canonical_default": True, "omit_default": True}
    )
    review_source: bool = field(
        default=False, metadata={"canonical_default": True, "omit_default": True}
    )
    fork_variant: Mapping[str, object] | None = field(
        default=None, metadata={"canonical_default": True, "omit_default": True}
    )
    review_feedback: Mapping[str, object] | None = field(
        default=None, metadata={"canonical_default": True, "omit_default": True}
    )
    loop_round: LoopRound | None = field(
        default=None, metadata={"canonical_default": True, "omit_default": True}
    )
    context_version: int | None = field(
        default=None, metadata={"canonical_default": True, "omit_default": True}
    )
    knowledge: Mapping[str, object] | None = field(
        default=None, metadata={"canonical_default": True, "omit_default": True}
    )


@dataclass(frozen=True)
class InputRef:
    name: str
    hash: Hash
    size: int
    media_type: str | None
    selected: PlanSource | None = field(
        default=None, metadata={"canonical_default": True, "omit_default": True}
    )


def _sources(
    binding: GraphBinding,
    stage: Address,
    chosen: tuple[Address | None, ...],
    incoming: Mapping[Address, Incoming],
    heads: Mapping[tuple[Address, str], AcceptedHeadView],
    inputs: Mapping[str, InputRef],
    source_attempts: Mapping[Address, int] | None,
) -> tuple[PlanSource, ...]:
    rows = []
    for i, source in enumerate(binding.sources):
        unit, output = binding_source(source, stage)
        if binding.form == "from_any" and (
            unit != chosen[0]
            or (unit is not None and (unit, output) not in heads)
            or (unit is None and output not in inputs)
        ):
            continue
        placement_index = 0 if binding.form == "collect" else i
        placement = binding.placements[placement_index] if binding.placements else None
        status: str | None = None
        ref: InputRef | AcceptedHeadView | None
        if unit is None:
            ref = inputs.get(output)
            if ref is None and binding.form != "collect":
                raise PlanError(binding.name)
            if ref is None:
                status = "absent"
        else:
            edge = incoming[unit]
            ref = heads.get((unit, output)) if edge.klass == "accepted" else None
            if ref is None and binding.form != "collect":
                raise PlanError(binding.name)
            if edge.klass == "accepted" and ref is None:
                status = "absent"
            else:
                status = edge.status or edge.klass
        if isinstance(ref, InputRef) and ref.selected is not None:
            rows.append(replace(ref.selected, placement=placement))
            if binding.form == "from_any":
                break
            continue
        rows.append(
            PlanSource(
                source,
                unit,
                status,
                output,
                ref.hash if ref else None,
                ref.size if ref else None,
                ref.media_type if ref else None,
                placement,
                str(ref.revision_id)
                if source_attempts is not None
                and isinstance(ref, AcceptedHeadView)
                and ref.revision_id
                else None,
                ref.revision
                if source_attempts is not None and isinstance(ref, AcceptedHeadView)
                else None,
                source_attempts.get(unit)
                if source_attempts is not None and unit is not None and ref
                else None,
            )
        )
        if binding.form == "from_any":
            break
    return tuple(rows)


def _describe_source(
    source: PlanSource, binding: GraphBinding, stages: Mapping[Address, GraphStage]
) -> PlanSource:
    """Resolve the exact selected output, never a sibling or an unchosen alternative."""
    producer = stages.get(source.unit) if source.unit is not None else None
    required = binding.required
    contract = InputContract(required)
    if source.unit is None and source.hash and source.output in binding.input_types:
        declared = binding.input_types[source.output]
        contract = InputContract(required, declared.form, declared.schema)
    if producer and source.hash:
        output = next((item for item in producer.outputs if item.name == source.output), None)
        if output:
            contract = InputContract(
                required=required,
                form=output.form,
                schema=output.schema.ref if output.schema else None,
                profile=output.profile,
                content_type=output.content_type,
            )
    return replace(source, contract=contract)


def seal_plan(
    stage: GraphStage,
    admit: Admit,
    incoming: Sequence[Incoming],
    heads: Mapping[tuple[Address, str], AcceptedHeadView],
    inputs: Mapping[str, InputRef],
    *,
    check_input_presence: bool = False,
    source_attempts: Mapping[Address, int] | None = None,
    graph_stages: Mapping[Address, GraphStage] | None = None,
    workspace_source: WorkspaceSource | None = None,
    describe_inputs: bool = False,
) -> SealedPlan:
    by_unit = {edge.upstream: edge for edge in incoming}
    available = frozenset(inputs) if check_input_presence else None
    outcome, bound = bind(stage.bindings, incoming, heads, available)
    if outcome.result != "release":
        for binding in stage.bindings:
            single, _ = bind((binding,), incoming, heads, available)
            if single.result == outcome.result:
                raise PlanError(binding.name)
    entries = tuple(
        PlanEntry(
            binding.name,
            binding.form,
            binding.select,
            _sources(
                binding, stage.address, bound[binding.name], by_unit, heads, inputs, source_attempts
            ),
        )
        for binding in stage.bindings
        if binding.name in bound
    )
    if describe_inputs:
        bindings = {binding.name: binding for binding in stage.bindings}
        entries = tuple(
            replace(
                entry,
                sources=tuple(
                    _describe_source(source, bindings[entry.binding], graph_stages or {})
                    for source in entry.sources
                ),
                needs=bindings[entry.binding].needs,
            )
            for entry in entries
        )
    members: dict[str, object] = {
        "address": admit.address,
        "attempt": admit.attempt,
        "entries": entries,
    }
    if check_input_presence:
        members["verified_delivery"] = True
    if describe_inputs:
        members["context_version"] = 1
    grant = None
    checks: dict[str, tuple[str, ...]] = {}
    parent, sep, key = stage.address.rpartition("/")
    if graph_stages:
        block = stage.kind_fields.get("handoff_for")
        if isinstance(block, dict):
            limits = block["transcript"]
            recipient = parent + sep + block["stage"]
            target = graph_stages[Address(recipient)]
            details = {
                "receiver": recipient,
                "instruction": target.kind_fields.get("instruction"),
                "outputs": [
                    {
                        "name": output.name,
                        "form": output.form,
                        "required": output.required,
                        "max_bytes": output.max_bytes,
                        "schema": output.schema.ref if output.schema else None,
                    }
                    for output in target.outputs
                    if not output.standard
                ],
                "bindings": [
                    {
                        "name": binding.name,
                        "sources": list(binding.sources),
                        "placements": list(binding.placements),
                        "required": binding.required,
                    }
                    for binding in target.bindings
                    if binding.name in block["bindings"]
                ],
                "selected": [
                    {
                        "source": src.binding_source,
                        "revision": src.revision_id,
                        "hash": src.hash,
                        "size": src.size,
                        "status": src.status,
                    }
                    for entry in entries
                    for src in entry.sources
                ],
                "notes_max_bytes": 2048,
            }
            grant = HandoffGrant(
                recipient,
                tuple(parent + sep + source for source in limits["sources"]),
                limits["max_entries"],
                limits["max_bytes"],
                write_canonical(details).decode(),
            )
            members["handoff"] = grant
        for entry in entries:
            for source in entry.sources:
                writer = graph_stages.get(source.unit) if source.unit is not None else None
                covered = writer.kind_fields.get("handoff_for") if writer else None
                if isinstance(covered, dict) and covered["stage"] == key and source.hash:
                    checks[entry.binding] = tuple(covered["bindings"])
        if checks:
            members["handoff_checks"] = checks
    collect_workspace = bool(
        graph_stages
        and any(
            peer.address.rpartition("/")[0] == parent
            and peer.kind_fields.get("workspace") == {"continue": key}
            for peer in graph_stages.values()
        )
    )
    if collect_workspace:
        members["collect_workspace"] = True
    if workspace_source:
        members["workspace_source"] = workspace_source
    standards = tuple(
        sorted(
            {
                output.name
                for output in stage.outputs
                if output.standard
                for peer in (graph_stages or {}).values()
                if peer.address.rpartition("/")[0] == parent
                for binding in peer.bindings
                if f"{key}.{output.name}" in binding.sources
            }
        )
    )
    if standards:
        members["standard_outputs"] = standards
    return SealedPlan(
        admit.address,
        admit.attempt,
        entries,
        hash_canonical(members),
        check_input_presence,
        grant,
        checks or None,
        collect_workspace,
        workspace_source,
        standards,
        context_version=1 if describe_inputs else None,
    )
