"""One stage against one provider's cells (03, A5 and 11.2): `judge_cell`, `provider_pointer`, and
the body of `Compiler.check_stage_cells`, the one entry through which a stage is judged against a
provider, for compile and for `fit` alike (R-03-30).

The placement cells are judged by `check_edge`'s own rule; every other cell by `judge_cell`, which
every registered check of phase `cells` calls too, so one rule decides when a cell is enough. Pure.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace

from mission_control.domain.engine.compiler.compile_state import RegistryError
from mission_control.domain.engine.compiler.compile_types import (
    Address,
    Cell,
    CompileWorld,
    EdgeConsumer,
    Need,
    ProviderCells,
    ProviderTableSlice,
    ResolvedOutputContract,
    ResolvedStage,
)
from mission_control.domain.engine.compiler.contracts.contract_resolver import (
    ContractResolver,
    cell,
    cell_ref,
    provider_name,
)
from mission_control.domain.engine.compiler.findings import DraftFinding, Remedy
from mission_control.domain.engine.compiler.manifest_pointer import join
from mission_control.domain.engine.compiler.manifest_types import JsonPointer, Placement, Ref
from mission_control.domain.engine.compiler.registry.registered_check import CellsCheck

FORM_CELLS = {
    "structured": "return_structured",
    "collection": "return_structured",
    "file": "return_files",
    "code_change": "return_code_change",
}
FORM_NEEDS = {
    "structured": "return structured output by schema",
    "collection": "return structured output by schema",
    "file": "return a file",
    "code_change": "return a code change",
}


def stage_pointer_of(where: str, stage: Address) -> str:
    """The stage's own pointer, read off a pointer under it; else the top container's."""
    marker = "/stages/"
    index = where.rfind(marker)
    if index >= 0:
        tail = where[index + len(marker) :].split("/", 1)[0]
        return where[: index + len(marker)] + tail
    return f"/workflow/stages/{stage.rsplit('/', 1)[-1]}"


def _fit_text(where: str, stage: Address) -> str:
    key = stage.rsplit("/", 1)[-1]
    return (
        f"Run `fit {stage_pointer_of(where, stage)}` to see which providers pass, or run `{key}` "
        "on one of them."
    )


def judge_cell(
    cell_read: Cell, where: JsonPointer, stage: Address, provider: Ref, need: str
) -> DraftFinding | None:
    """The rule of 11.2 as one function: a draft finding, or None when the cell is enough."""
    key = stage.rsplit("/", 1)[-1]
    name = str(provider).split("@", 1)[0]
    cell_name = f"cell:{name.split(':', 1)[-1]}/{cell_read.name}"
    remedy = Remedy(_fit_text(where, stage))
    if not cell_read.guarantee:
        if cell_read.level == "absent":
            what = f"Stage `{key}` would {need}. Provider `{name}` does not offer it."
            why = f"`{cell_name}` is `absent`: an experience, not a guarantee."
            return DraftFinding("EXPERIENCE_MISSING", "absent", where, what, why, remedy)
        return None
    if cell_read.level != "absent" and cell_read.proof_state == "qualified":
        if cell_read.stability in ("beta", "preview"):
            what = (
                f"Stage `{key}` must {need}. Provider `{name}` keeps it on a "
                f"`{cell_read.stability}` cell."
            )
            why = f"`{cell_name}` is `qualified` and `{cell_read.stability}`."
            text = "A line on the launch plan; a launch policy may refuse it."
            return DraftFinding(
                "CELL_NOT_STABLE", cell_read.stability, where, what, why, Remedy(text)
            )
        return None
    if cell_read.enforcement is not None:
        return None
    if cell_read.level == "absent":
        what = f"Stage `{key}` must {need}. Provider `{name}` cannot."
        why = (
            f"`{cell_name}` is `absent` and names no enforcement of Mission Control: a missing "
            "guarantee refuses at compile unless Mission Control can enforce it another way."
        )
        return DraftFinding("GUARANTEE_ABSENT", None, where, what, why, remedy)
    what = f"Stage `{key}` must {need}. Provider `{name}` is not qualified to."
    why = f"`{cell_name}` is `{cell_read.proof_state}` at its pin, not `qualified`."
    return DraftFinding("CELL_NOT_QUALIFIED", cell_read.proof_state, where, what, why, remedy)


def provider_pointer(stage: ResolvedStage) -> JsonPointer:
    """The field that set the stage's effective provider (A5): its own `environment/provider`,
    else the workflow's, else the stage itself when a profile layer or the host stage set it; for a
    stage no layer gives a provider, its own `environment/provider`, where the open item points."""
    value = stage.environment.values.get("provider")
    own = join(stage.where, "environment", "provider")
    if value is None or value.set_by == "stage":
        return own
    if value.set_by == "workflow":
        return JsonPointer("/workflow/environment/provider")
    return stage.where


def cells_at_pin(table: ProviderTableSlice, provider: Ref) -> ProviderCells | str:
    """The provider's row at its pin, or why there is none: `not_in_table` or `not_at_pin`."""
    name, _, version = str(provider).partition("@")
    row = table.cells.get(name)
    if row is None:
        return "not_in_table"
    if row.pin != version:
        return "not_at_pin"
    return row


@dataclass
class StageJudgement:
    """What judging one stage on one provider gave: drafts, with what each is about."""

    drafts: list[DraftFinding] = field(default_factory=list)
    placements: dict[str, list[Placement | None]] = field(default_factory=dict)
    workable: dict[str, list[list[Placement]]] = field(default_factory=dict)


def judge_needs(
    resolver: ContractResolver,
    needs: Sequence[Need],
    consumer: EdgeConsumer,
    out: StageJudgement,
) -> None:
    """Every input of a stage, by the binding's form (A5's table)."""
    for need in needs:
        planned: list[Placement | None] = []
        workable: list[list[Placement]] = []
        if need.binding_form == "collect":
            no_cells = replace(consumer, cells=None)
            per_member = replace(need, max_bytes=None)
            sizes: list[int] = []
            for source in need.sources:
                if source.promise is None:
                    continue
                result = resolver.check_edge(source.promise, per_member, no_cells, None)
                out.drafts += result.findings
                if source.promise.max_bytes is not None:
                    sizes.append(source.promise.max_bytes)
            resolved = [s for s in need.sources if s.promise is not None]
            if resolved and len(sizes) == len(need.sources):
                whole = replace(need, select=None, fields=(), form=None, facts=())
                result = resolver.check_edge(
                    _collection(need, sum(sizes)), whole, consumer, need.placement
                )
                out.drafts += result.findings
                planned.append(result.planned)
                workable.append(list(result.workable))
            else:
                planned.append(None)
                workable.append([])
        else:
            for source in need.sources:
                if source.promise is None:
                    planned.append(None)
                    workable.append([])
                    continue
                result = resolver.check_edge(source.promise, need, consumer, need.placement)
                out.drafts += result.findings
                planned.append(result.planned)
                workable.append(list(result.workable))
        out.placements[need.binding] = planned
        out.workable[need.binding] = workable


def _collection(need: Need, size: int) -> ResolvedOutputContract:
    members = ", ".join(source.source for source in need.sources)
    return ResolvedOutputContract(
        stage=Address(""),
        name=f"[{members}]",
        profile=None,
        form="collection",
        schema=None,
        media_type=None,
        required=need.required,
        max_bytes=size,
        checks=(),
        digest={},
        facts=(),
        requires=(),
        set_by={},
    )


def judge_stage(
    resolver: ContractResolver,
    stage: ResolvedStage,
    provider: Ref,
    world: CompileWorld,
    inline_limit: int | None,
    cells_checks: Sequence[CellsCheck],
    name_refusal: Callable[[Ref, JsonPointer], DraftFinding | None],
) -> StageJudgement:
    """A5's `check_stage_cells`, steps 0 to 6; the compiler completes the drafts (step 7)."""
    out = StageJudgement()
    where = provider_pointer(stage)
    unusable = name_refusal(provider, where)  # 0.
    if unusable is not None:
        out.drafts.append(unusable)
        return out
    row = cells_at_pin(world.provider_table, provider)  # 1.
    if isinstance(row, str):
        out.drafts.append(_no_cells(row, stage, provider, where, world.provider_table))
        return out
    consumer = EdgeConsumer(stage.address, stage.decl.kind, row, inline_limit, where)
    judge_needs(resolver, stage.needs, consumer, out)  # 2.
    for output in stage.outputs.outputs.values():  # 3.
        name = FORM_CELLS.get(output.form)
        if name is not None:
            found = judge_cell(
                cell(row, name), where, stage.address, provider, FORM_NEEDS[output.form]
            )
            if found is not None:
                out.drafts.append(found)
    if stage.opens_session:  # 4.
        found = judge_cell(
            cell(row, "submit_tool"), where, stage.address, provider, "reach the submit tool"
        )
        if found is not None:
            out.drafts.append(found)
    gated = stage.environment.values.get("gated_tool_classes")
    for klass in gated.value if gated is not None and isinstance(gated.value, list | tuple) else ():
        found = judge_cell(
            cell(row, f"approval_{klass}"), where, stage.address, provider, f"gate {klass}"
        )
        if found is not None:
            out.drafts.append(found)
    for check in cells_checks:  # 6.
        for draft in check.run(stage, row, where, world):
            if draft.code not in check.codes:
                raise RegistryError(
                    f"the check {check.name} returned {draft.code}, which its codes lack"
                )
            out.drafts.append(draft)
    return out


def _no_cells(
    reason: str, stage: ResolvedStage, provider: Ref, where: JsonPointer, table: ProviderTableSlice
) -> DraftFinding:
    key = stage.address.rsplit("/", 1)[-1]
    name, _, version = str(provider).partition("@")
    if reason == "not_in_table":
        what = f"Stage `{key}` runs on `{provider}`, which the Provider table does not hold."
        why = f"The Provider table has no row for `{name}`."
    else:
        row = table.cells.get(name)
        pin = row.pin if row is not None else ""
        what = f"Stage `{key}` runs on `{provider}`, which is not the Provider table's pin."
        why = f"The Provider table holds `{name}` at the pin `{pin}`; the stage names `{version}`."
    return DraftFinding(
        "GUARANTEE_ABSENT", reason, where, what, why, Remedy(_fit_text(where, stage.address))
    )


__all__ = [
    "StageJudgement",
    "cell",
    "cell_ref",
    "cells_at_pin",
    "judge_cell",
    "judge_needs",
    "judge_stage",
    "provider_name",
    "provider_pointer",
]
