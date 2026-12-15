"""One stage against one provider's cells (03, A5 and 11.2): `judge_cell`, `provider_pointer`, and
the body of `Compiler.check_stage_cells`, the one entry through which a stage is judged against a
provider, for compile and for `fit` alike (R-03-30).

The placement cells are judged by `check_edge`'s own rule; every other cell by `judge_cell`, which
every registered check of phase `cells` calls too, so one rule decides when a cell is enough. Pure.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace

from mission_control.domain.engine.compiler.accepted_names import find_accepted_item
from mission_control.domain.engine.compiler.compile_types import (
    UNSTABLE,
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
    read_cell,
    write_cell_name,
)
from mission_control.domain.engine.compiler.findings import DraftFinding, Remedy
from mission_control.domain.engine.compiler.manifest_pointer import join
from mission_control.domain.engine.compiler.manifest_types import (
    JsonPointer,
    Placement,
    Ref,
    drop_version,
    read_key,
    split_ref,
)
from mission_control.domain.engine.compiler.refusal_texts import (
    UNSTABLE_TEXT,
    write_fit_remedy,
)
from mission_control.domain.engine.compiler.registry.compiler_registries import CompilerRegistries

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


def judge_cell(
    cell_read: Cell,
    where: JsonPointer,
    stage: Address,
    provider: Ref,
    need: str,
    stage_where: JsonPointer | None = None,
) -> DraftFinding | None:
    """The rule of 11.2 as one function: a draft finding, or None when the cell is enough.

    03's five-argument call stays valid (7.3, 11.2, A5). `stage_where`, the stage's own pointer,
    is what the `fit` remedy names; 03's own calls always give it (reading 28). Without it, the
    remedy names `/workflow/stages/<key>`, 5.9's form, which is the stage's pointer for a stage of
    the top container and may address nothing for a stage in a body or a fragment."""
    key = read_key(stage)
    name = drop_version(provider)
    cell_name = write_cell_name(provider, cell_read.name)
    own = stage_where if stage_where is not None else join("/workflow/stages", key)
    remedy = Remedy(write_fit_remedy(own, stage))
    if not cell_read.guarantee:
        if cell_read.level == "absent":
            what = f"Stage `{key}` would {need}. Provider `{name}` does not offer it."
            why = f"`{cell_name}` is `absent`: an experience, not a guarantee."
            return DraftFinding("EXPERIENCE_MISSING", "absent", where, what, why, remedy)
        return None
    if cell_read.level != "absent" and cell_read.proof_state == "qualified":
        if cell_read.stability in UNSTABLE:
            what = (
                f"Stage `{key}` must {need}. Provider `{name}` keeps it on a "
                f"`{cell_read.stability}` cell."
            )
            why = f"`{cell_name}` is `qualified` and `{cell_read.stability}`."
            text = UNSTABLE_TEXT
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
    what = f"Stage `{key}` must {need}. Provider `{name}` is not qualified to {need}."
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


# Where in the manifest each layer of a stage's settings is named (SD-165: every setting records
# the layer that set it), so a refusal about a setting points at the line an author changes.
_LAYER_FIELD = {
    "agent_profile": "agent_profile",
    "harness_profile": "harness_profile",
    "instruction_part": "agent_profile",
}


def setting_source(stage: ResolvedStage, name: str) -> tuple[JsonPointer, str]:
    """The pointer that set the stage's setting `name`, and a phrase naming that layer: the
    stage's own `environment/<name>`, the workflow's, the profile field the stage names, or the
    workflow's `workflow_profile`. A stage in a body or fragment falls back to its own pointer."""
    value = stage.environment.values.get(name)
    layer = value.set_by if value is not None else "stage"
    profile = stage.decl.kind_fields.get(_LAYER_FIELD.get(layer, ""))
    if layer == "stage":
        return join(stage.where, "environment", name), "the stage's own environment"
    if layer == "workflow":
        return JsonPointer(f"/workflow/environment/{name}"), "the workflow's environment"
    if layer == "workflow_profile":
        return JsonPointer("/workflow/workflow_profile"), "the workflow's workflow_profile"
    if layer in _LAYER_FIELD:
        named = f"`{profile}`" if isinstance(profile, str) else f"the stage's {layer}"
        field = _LAYER_FIELD[layer]
        return join(stage.where, field), f"{named} (the stage's `{field}`)"
    return stage.where, f"the {layer.replace('_', ' ')} layer"


def read_cells_at_pin(table: ProviderTableSlice, provider: Ref) -> ProviderCells | str:
    """The provider's row at its pin, or why there is none: `not_in_table` or `not_at_pin`."""
    name, version = split_ref(provider)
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


def _registration_pair(need: Need, needs: Sequence[Need], consumer: EdgeConsumer) -> bool:
    """Both outputs must come directly from one producer. The receipt names its exact revision."""
    if (
        consumer.kind != "agent"
        or consumer.cells is None
        or drop_version(consumer.cells.provider) != "provider:deep_agents"
    ):
        return False
    proof = next((n for n in needs if n.binding == need.registered_by), None)
    if proof is None or any(
        n.binding_form != "from" or n.select is not None or not n.required or len(n.sources) != 1
        for n in (need, proof)
    ):
        return False
    report, receipt = need.sources[0].promise, proof.sources[0].promise
    return (
        report is not None
        and report.form == "file"
        and report.required
        and report.content_type is not None
        and report.profile is not None
        and receipt is not None
        and receipt.form == "receipt"
        and receipt.required
        and report.stage == receipt.stage
    )


def judge_needs(
    resolver: ContractResolver,
    needs: Sequence[Need],
    consumer: EdgeConsumer,
    out: StageJudgement,
) -> None:
    """Every input of a stage, by the binding's form (A5's table)."""
    for need in needs:
        if need.placement == "both" and consumer.kind != "agent":
            out.drafts.append(
                DraftFinding(
                    "PLACEMENT_NOT_ALLOWED",
                    "provider_cannot",
                    join(need.where, "placement"),
                    f"Input {need.binding} requests a file and an opening message.",
                    "Only an agent stage receives an opening message.",
                    Remedy("Bind this input on an agent stage or remove placement."),
                )
            )
        if need.sections and (
            not need.required
            or need.binding_form != "from"
            or not need.opened
            or need.placement not in {"file", "both", "reference"}
        ):
            out.drafts.append(
                DraftFinding(
                    "PLACEMENT_NOT_ALLOWED",
                    "provider_cannot",
                    join(need.where, "needs", "sections"),
                    f"Input {need.binding} needs named sections inside one JSON document.",
                    "The receiving agent must open the exact document containing these sections.",
                    Remedy("Use one required file or reference with needs.opened and from."),
                )
            )
        if need.registered_by and not _registration_pair(need, needs, consumer):
            out.drafts.append(
                DraftFinding(
                    "PLACEMENT_NOT_ALLOWED",
                    "provider_cannot",
                    join(need.where, "needs", "registered_by"),
                    f"Input {need.binding} cannot verify registration with {need.registered_by}.",
                    "Require the complete typed candidate and receipt from the same stage.",
                    Remedy("Bind both required outputs directly on one Deep Agents reader."),
                )
            )
        if need.all_pages and (not need.opened or need.placement != "reference"):
            out.drafts.append(
                DraftFinding(
                    "PLACEMENT_NOT_ALLOWED",
                    "provider_cannot",
                    join(need.where, "needs", "all_pages"),
                    f"Input {need.binding} requires page coverage before submission.",
                    "Only reference openings attest the returned byte ranges.",
                    Remedy("Use reference placement with needs.opened or remove needs.all_pages."),
                )
            )
        if need.opened and (
            need.placement not in {"file", "both", "reference"}
            or consumer.kind != "agent"
            or consumer.cells is None
            or drop_version(consumer.cells.provider) != "provider:deep_agents"
        ):
            out.drafts.append(
                DraftFinding(
                    "PLACEMENT_NOT_ALLOWED",
                    "provider_cannot",
                    join(need.where, "needs", "opened"),
                    f"Input {need.binding} requires an observed opening before submission.",
                    "This requires the Deep Agents reader and an explicit file or reference.",
                    Remedy(
                        "Choose file or reference placement on an agent or remove needs.opened."
                    ),
                )
            )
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
    registries: CompilerRegistries,
    name_refusal: Callable[[Ref, JsonPointer], DraftFinding | None],
) -> StageJudgement:
    """A5's `check_stage_cells`, steps 0 to 6; the compiler completes the drafts (step 7)."""
    out = StageJudgement()
    where = provider_pointer(stage)
    unusable = name_refusal(provider, where)  # 0.
    if unusable is not None:
        out.drafts.append(unusable)
        return out
    row = read_cells_at_pin(world.provider_table, provider)  # 1.
    if isinstance(row, str):
        out.drafts.append(_no_cells(row, stage, provider, where, world.provider_table))
        return out
    setting = stage.environment.values.get("model")
    model = find_accepted_item(world, Ref(str(setting.value))) if setting else None
    consumer = EdgeConsumer(
        stage.address,
        stage.decl.kind,
        row,
        inline_limit,
        where,
        stage.where,
        model=model.body if model else {},
    )
    judge_needs(resolver, stage.needs, consumer, out)  # 2.
    for cell_name, need in list_cells_to_judge(stage):  # 3. to 5.
        found = judge_cell(
            read_cell(row, cell_name), where, stage.address, provider, need, stage_where=stage.where
        )
        if found is not None and cell_name.startswith("approval_"):
            found = _gate_source(found, stage, cell_name.removeprefix("approval_"))
        if found is not None:
            out.drafts.append(found)
    for check in registries.cells_checks():  # 6.
        for draft in check.run(stage, row, where, world):
            out.drafts.append(registries.accept(check, draft))
    return out


def _gate_source(found: DraftFinding, stage: ResolvedStage, klass: str) -> DraftFinding:
    """A gate the provider cannot keep is a setting's demand, not the provider's choice: point at
    the layer that set `gated_tool_classes` and name the ways out."""
    where, layer = setting_source(stage, "gated_tool_classes")
    why = f"{found.why} `gated_tool_classes` includes `{klass}`, set by {layer}."
    text = (
        f"Remove `{klass}` from `gated_tool_classes` (or choose a workflow_profile without it), "
        f"or {found.remedy.text[0].lower()}{found.remedy.text[1:]}"
    )
    return replace(found, where=where, why=why, remedy=Remedy(text))


def list_cells_to_judge(stage: ResolvedStage) -> list[tuple[str, str]]:
    """Each cell `judge_cell` judges for the stage, with what the stage needs of it: the cell of
    each output's form (3.), the submit tool's (4.), and the approval cell of each gated tool
    class (5.)."""
    cells = [
        (FORM_CELLS[output.form], FORM_NEEDS[output.form])
        for output in stage.outputs.outputs.values()
        if not output.standard and output.form in FORM_CELLS
    ]
    if isinstance(stage.decl.kind_fields.get("workspace"), dict):
        cells.append(("continue_workspace", "restore an accepted predecessor workspace"))
    if stage.opens_session:
        cells.append(("submit_tool", "reach the submit tool"))
    gated = stage.environment.values.get("gated_tool_classes")
    classes = gated.value if gated is not None and isinstance(gated.value, list | tuple) else ()
    cells.extend((f"approval_{klass}", f"gate {klass}") for klass in classes)
    return cells


def _no_cells(
    reason: str, stage: ResolvedStage, provider: Ref, where: JsonPointer, table: ProviderTableSlice
) -> DraftFinding:
    key = read_key(stage.address)
    name, version = split_ref(provider)
    if reason == "not_in_table":
        what = f"Stage `{key}` runs on `{provider}`, which the Provider table does not hold."
        why = f"The Provider table has no row for `{name}`."
    else:
        row = table.cells.get(name)
        pin = row.pin if row is not None else ""
        what = f"Stage `{key}` runs on `{provider}`, which is not the Provider table's pin."
        why = f"The Provider table holds `{name}` at the pin `{pin}`; the stage names `{version}`."
    return DraftFinding(
        "GUARANTEE_ABSENT",
        reason,
        where,
        what,
        why,
        Remedy(write_fit_remedy(stage.where, stage.address)),
    )
