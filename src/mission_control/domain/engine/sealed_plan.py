"""Seal an admitted unit's input references from the decided view (05 §7.5)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from mission_control.domain.engine.canonical_json import Hash, hash_canonical
from mission_control.domain.engine.compiler.compile_types import (
    Address,
    BindingForm,
    GraphBinding,
    GraphStage,
)
from mission_control.domain.engine.compiler.manifest_types import JsonPointer
from mission_control.domain.engine.engine_errors import PlanError
from mission_control.domain.engine.scheduler.activation import Incoming, bind, binding_source
from mission_control.domain.engine.scheduler.decisions import Admit
from mission_control.domain.engine.scheduler.state import AcceptedHeadView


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


@dataclass(frozen=True)
class PlanEntry:
    binding: str
    form: BindingForm
    select: JsonPointer | None
    sources: tuple[PlanSource, ...]


@dataclass(frozen=True)
class SealedPlan:
    address: Address
    attempt: int
    entries: tuple[PlanEntry, ...]
    hash: Hash


@dataclass(frozen=True)
class InputRef:
    name: str
    hash: Hash
    size: int
    media_type: str | None


def _sources(
    binding: GraphBinding,
    stage: Address,
    chosen: tuple[Address | None, ...],
    incoming: Mapping[Address, Incoming],
    heads: Mapping[tuple[Address, str], AcceptedHeadView],
    inputs: Mapping[str, InputRef],
) -> tuple[PlanSource, ...]:
    rows = []
    for i, source in enumerate(binding.sources):
        unit, output = binding_source(source, stage)
        if binding.form == "from_any" and (
            unit != chosen[0] or (unit is not None and (unit, output) not in heads)
        ):
            continue
        placement_index = 0 if binding.form == "collect" else i
        placement = binding.placements[placement_index] if binding.placements else None
        status: str | None = None
        ref: InputRef | AcceptedHeadView | None
        if unit is None:
            ref = inputs.get(output)
            if ref is None:
                raise PlanError(binding.name)
        else:
            edge = incoming[unit]
            ref = heads.get((unit, output)) if edge.klass == "accepted" else None
            if ref is None and binding.form != "collect":
                raise PlanError(binding.name)
            if edge.klass == "accepted" and ref is None:
                status = "absent"
            else:
                status = edge.status or edge.klass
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
            )
        )
        if binding.form == "from_any":
            break
    return tuple(rows)


def seal_plan(
    stage: GraphStage,
    admit: Admit,
    incoming: Sequence[Incoming],
    heads: Mapping[tuple[Address, str], AcceptedHeadView],
    inputs: Mapping[str, InputRef],
) -> SealedPlan:
    by_unit = {edge.upstream: edge for edge in incoming}
    outcome, bound = bind(stage.bindings, incoming, heads)
    if outcome.result != "release":
        for binding in stage.bindings:
            single, _ = bind((binding,), incoming, heads)
            if single.result == outcome.result:
                raise PlanError(binding.name)
    entries = tuple(
        PlanEntry(
            binding.name,
            binding.form,
            binding.select,
            _sources(binding, stage.address, bound[binding.name], by_unit, heads, inputs),
        )
        for binding in stage.bindings
        if binding.name in bound
    )
    digest = hash_canonical(
        {"address": admit.address, "attempt": admit.attempt, "entries": entries}
    )
    return SealedPlan(admit.address, admit.attempt, entries, digest)
