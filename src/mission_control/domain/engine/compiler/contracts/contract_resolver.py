"""The Contract resolver (03, 7.2; A4 to A6): resolve a stage's output contracts and the workflow's
inputs' promises, check one edge, lower a schema for a provider.

It is pure, knows no kind and reads a provider only as `ProviderCells` and `ProviderSchemaSubset`.
It returns draft findings, which the compiler completes (7.4). `items` are the resolved catalog
items by the ref as written, from pass 7.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any, Literal, cast

import jsonschema

from mission_control.domain.engine.compiler.compile_types import (
    UNSTABLE,
    Address,
    CatalogItem,
    Cell,
    EdgeConsumer,
    EdgeResult,
    Layer,
    LoweredSchema,
    Need,
    ProviderCells,
    ProviderSchemaSubset,
    ResolvedCheck,
    ResolvedOutputContract,
    ResolvedOutputs,
    Schema,
    StageAt,
    TransferProfile,
)
from mission_control.domain.engine.compiler.contracts.schema_dialect import (
    allows_pointer,
    compare_fact_type,
    emits_field,
    find_outside_dialect,
    find_schema_at,
    list_properties,
)
from mission_control.domain.engine.compiler.findings import DraftFinding, Edit, make_draft
from mission_control.domain.engine.compiler.manifest_pointer import escape, join
from mission_control.domain.engine.compiler.manifest_types import (
    PLACEMENTS,
    DeclaredFact,
    Form,
    JsonPointer,
    OutputContract,
    Placement,
    Ref,
    StageDecl,
    WorkflowInput,
    content_type_ref,
    drop_version,
    read_key,
)
from mission_control.domain.engine.compiler.media_blocks import MAX_MEDIA_BYTES, block_type
from mission_control.domain.engine.compiler.refusal_texts import (
    LOOSENED_WHY,
    UNSTABLE_TEXT,
    write_fact_twice,
    write_fit_remedy,
    write_outside_dialect,
)

CellState = str  # "usable", "absent", "does_not_fit", or a proof state below `qualified`
PROOF_ORDER = ("not_read", "documented", "implemented", "tested", "integrated")
CELL_NEEDS = {
    "receive_files": "receive files",
    "receive_binary": "receive binary files",
    "open_reference": "open a reference",
}


def make_absent_cell(name: str) -> Cell:
    """The cell a provider's rows lack: `absent`, with no enforcement (A5)."""
    return Cell(name, "absent", "not_read", True, None, "ga", None)


def read_cell(cells: ProviderCells, name: str) -> Cell:
    return cells.cells.get(name) or make_absent_cell(name)


def name_provider(cells: ProviderCells) -> str:
    """`provider:<id>`, the provider without its version, as a finding names it."""
    return drop_version(cells.provider)


def name_cell(cells: ProviderCells, name: str) -> str:
    return write_cell_name(cells.provider, name)


def write_cell_name(provider: Ref, cell: str) -> str:
    """`cell:<provider id>/<cell>`, as a finding names a cell."""
    _, provider_id = drop_version(provider).split(":", 1)
    return f"cell:{provider_id}/{cell}"


def classify_cell(cells: ProviderCells, name: str) -> CellState:
    c = read_cell(cells, name)
    if c.level == "absent":
        return "absent"
    if c.proof_state == "qualified":
        return "usable"
    return c.proof_state


def _worst(a: CellState, b: CellState) -> CellState:
    def rank(s: CellState) -> int:
        if s == "absent":
            return 0
        if s == "usable":
            return 99
        return 1 + PROOF_ORDER.index(s) if s in PROOF_ORDER else 50

    return a if rank(a) <= rank(b) else b


@dataclass(frozen=True)
class PlacementStates:
    """What each placement's cell allows for one edge on one provider (A4): the state of each,
    the cell each reads, those that work in the fixed order, and the inline limit."""

    state: Mapping[str, CellState]
    cell_of: Mapping[str, str]
    workable: tuple[Placement, ...]
    inline_limit: int


def _judge_placements(
    promise: ResolvedOutputContract,
    consumer: EdgeConsumer,
    cells: ProviderCells,
    need: Need,
    placement: Placement | None,
) -> PlacementStates:
    assert promise.max_bytes is not None and consumer.inline_limit_bytes is not None
    ceiling = read_cell(cells, "inline_ceiling").limit
    inline_limit = (
        consumer.inline_limit_bytes
        if ceiling is None
        else min(consumer.inline_limit_bytes, ceiling)
    )
    members = (
        [source.promise for source in need.sources if source.promise]
        if need.binding_form == "collect" and promise.form == "collection"
        else [promise]
    )
    binary = any(
        member.form == "file" and not (member.media_type or "").startswith("text/")
        for member in members
    )
    file_cell = "receive_files"
    file_state = classify_cell(cells, "receive_files")
    if binary:
        binary_state = classify_cell(cells, "receive_binary")
        if _worst(file_state, binary_state) != file_state:
            file_cell, file_state = "receive_binary", binary_state
    fits = (
        promise.form in ("text", "structured") or (promise.standard and promise.name == "answers")
    ) and promise.max_bytes <= inline_limit
    # File content enters the prompt only by an explicit request. Existing defaults stay put.
    agent = consumer.kind == "agent" and drop_version(cells.provider) == "provider:deep_agents"
    if (
        agent
        and placement in {"inline", "both"}
        and (promise.form == "file" or need.binding_form == "collect")
    ):
        if binary:
            inline_limit = min(inline_limit, MAX_MEDIA_BYTES)
        fits = promise.max_bytes <= inline_limit and all(
            member.form in {"text", "structured"}
            or (
                member.form == "file"
                and block_type((member.media_type or "").lower(), consumer.model) is not None
            )
            for member in members
        )
    state: dict[str, CellState] = {
        "inline": "usable" if fits else "does_not_fit",
        "file": file_state,
        "both": file_state if agent and fits else "does_not_fit",
        "reference": classify_cell(cells, "open_reference"),
    }
    workable = tuple(p for p in PLACEMENTS if state[p] == "usable")
    return PlacementStates(
        state,
        {"file": file_cell, "both": file_cell, "reference": "open_reference"},
        workable,
        inline_limit,
    )


def _source_of(promise: ResolvedOutputContract) -> str:
    return f"{promise.stage}.{promise.name}" if promise.stage else f"inputs.{promise.name}"


class ContractResolver:
    """The one Contract resolver: pure, with no state."""

    # --- A4: output contracts ----------------------------------------------------------------

    def resolve_outputs(
        self,
        stage: StageDecl,
        at: StageAt,
        transfer: TransferProfile | None,
        items: Mapping[Ref, CatalogItem],
    ) -> ResolvedOutputs:
        findings: list[DraftFinding] = []
        outputs: dict[str, ResolvedOutputContract] = {}
        fact_owner: dict[str, str] = {}
        for output in stage.outputs:
            if output.name in at.skip:
                continue
            base = join(at.where, "outputs", output.name)
            resolved, found = self._resolve_one(output, base, at.address, transfer, items)
            findings += found
            if resolved is None:
                continue
            duplicate = self._duplicate_fact(output, resolved, base, fact_owner)
            if duplicate is not None:
                findings.append(duplicate)
                continue
            outputs[output.name] = resolved
        return ResolvedOutputs(at.address, outputs, tuple(findings))

    def _duplicate_fact(
        self,
        output: OutputContract,
        resolved: ResolvedOutputContract,
        base: str,
        fact_owner: dict[str, str],
    ) -> DraftFinding | None:
        """Two resolved facts of one stage with one name: KEY_DUPLICATE, `fact`, at the second
        output's `facts` when the author wrote them, else its `profile` (A4 step 4)."""
        for fact in resolved.facts:
            first = fact_owner.get(fact.name)
            if first is not None and first != output.name:
                where = join(base, "facts") if output.facts is not None else join(base, "profile")
                return write_fact_twice(fact.name, first, output.name, where)
        for fact in resolved.facts:
            fact_owner.setdefault(fact.name, output.name)
        return None

    def _resolve_one(
        self,
        output: OutputContract,
        base: JsonPointer,
        address: Address,
        transfer: TransferProfile | None,
        items: Mapping[Ref, CatalogItem],
    ) -> tuple[ResolvedOutputContract | None, list[DraftFinding]]:
        """One output over the author's value, its contract profile and the transfer profile
        (A4), then A4's steps 1 to 4; None with the findings when anything refused or is open."""
        if output.profile is not None and output.profile not in items:
            return None, []  # refused in pass 7: the output is not whole
        profile = items.get(output.profile) if output.profile else None
        if output.content_type:
            card = items.get(content_type_ref(output.content_type))
            if card is None:
                return None, []
            profiles = card.body.get("contractProfiles")
            if (
                card.body.get("key") != output.content_type
                or profile is None
                or not isinstance(profiles, list)
                or profile.ref not in profiles
                or not isinstance(card.body.get("requiredFacets"), list)
            ):
                return None, [
                    make_draft(
                        "CONTENT_TYPE_INVALID",
                        "contract_profile",
                        join(base, "content_type"),
                        "This card does not admit the selected contract profile.",
                        "A domain output needs a compatible pinned card.",
                        "Select a profile listed by the mirrored content type.",
                    )
                ]
        elif profile is not None and profile.body.get("candidate_registration"):
            return None, [
                make_draft(
                    "CONTENT_TYPE_INVALID",
                    "key",
                    join(base, "content_type"),
                    "Candidate registration requires a typed output.",
                    "The registration needs its domain submission contract.",
                    "Name the content type served by this output.",
                )
            ]
        layered = _layer_fields(output, transfer, items)
        found = self._loosened(output, layered.given, items, base)
        found += _open_items(output, layered, base)  # step 1
        schema = _schema_of(layered.value("schema"), items)
        if schema is not None:  # step 2
            outside = find_outside_dialect(schema.document)
            if outside:
                where = join(base, layered.read_field("schema"))
                found.append(write_outside_dialect(str(schema.ref), outside, where))
        checks, check_findings, missing = _resolve_checks(layered, base, items)  # step 3
        found += check_findings
        if missing:
            return None, found
        facts = _facts(layered.value("facts"))
        form = layered.value("form")
        if schema is not None:  # step 4
            # A conflicting form is already refused. Validate facts against the promised form.
            promised_form = layered.given.get("form", form)
            fact_schema = replace(
                schema, document=_value_schema(schema.document, promised_form == "collection")
            )
            found += _check_facts(facts, fact_schema, base, layered.read_field("facts"))
        if found or form is None:
            return None, found
        media_type = layered.value("media_type")
        max_bytes = layered.value("max_bytes")
        digest = layered.value("digest")
        requires = layered.value("requires")
        return (
            ResolvedOutputContract(
                stage=address,
                name=output.name,
                profile=output.profile,
                content_type=output.content_type,
                form=cast(Form, form),
                schema=schema,
                array_valued_rows=(
                    form == "collection"
                    and schema is not None
                    and schema.document.get("type") == "array"
                ),
                media_type=media_type if isinstance(media_type, str) else None,
                required=bool(layered.value("required")),
                max_bytes=max_bytes if isinstance(max_bytes, int) else None,
                checks=tuple(checks),
                digest=digest if isinstance(digest, dict) else {},
                facts=facts,
                requires=tuple(requires) if isinstance(requires, list | tuple) else (),
                set_by=layered.set_by,
            ),
            [],
        )

    def _loosened(
        self,
        output: OutputContract,
        given: Mapping[str, object],
        items: Mapping[Ref, CatalogItem],
        base: JsonPointer,
    ) -> list[DraftFinding]:
        found: list[DraftFinding] = []

        def loosened(field: str, mine: object, theirs: object, edit: bool) -> None:
            at = join(base, field)
            what = (
                f"The output `{output.name}` writes `{field}` {_show(mine)}; its contract profile "
                f"gives {_show(theirs)}."
            )
            text = (
                f"Remove `{field}`, so that the contract profile's applies."
                if edit
                else f"Keep every entry of the contract profile's `{field}`."
            )
            found.append(
                make_draft(
                    "PROFILE_LOOSENED",
                    field,
                    at,
                    what,
                    LOOSENED_WHY,
                    text,
                    Edit("remove", at) if edit else None,
                )
            )

        if not given:
            return found
        if output.form is not None and "form" in given and output.form != given["form"]:
            loosened("form", output.form, given["form"], True)
        if output.schema is not None and isinstance(given.get("schema"), str):
            mine, theirs = items.get(output.schema), items.get(Ref(cast(str, given["schema"])))
            if mine is not None and theirs is not None and mine.ref != theirs.ref:
                loosened("schema", output.schema, given["schema"], True)
        if (
            output.media_type is not None
            and "media_type" in given
            and output.media_type != given["media_type"]
        ):
            loosened("media_type", output.media_type, given["media_type"], True)
        theirs_max = given.get("max_bytes")
        if (
            output.max_bytes is not None
            and isinstance(theirs_max, int)
            and output.max_bytes > theirs_max
        ):
            loosened("max_bytes", output.max_bytes, theirs_max, True)
        if output.required is False and given.get("required") is True:
            loosened("required", False, True, True)
        if output.checks is not None and "checks" in given:
            mine_checks = {(ref, sev) for ref, _, sev, _ in _checks(output.checks)}
            mine_refs = {_exact(items, ref) for ref, _ in mine_checks}
            for ref, _, severity, _ in _checks(given["checks"]):
                exact = _exact(items, ref)
                mine_severity = [s for r, s in mine_checks if _exact(items, r) == exact]
                if exact not in mine_refs or (severity == "block" and "warn" in mine_severity):
                    loosened("checks", "a list without it", f"`{ref}` ({severity})", False)
                    break
        for field in ("facts", "requires"):
            mine_list = getattr(output, field)
            theirs_list = given.get(field)
            if mine_list is not None and isinstance(theirs_list, list):
                mine_json = [_plain(x) for x in mine_list]
                if any(_plain(entry) not in mine_json for entry in theirs_list):
                    loosened(field, "a list without an entry", "more entries", False)
        return found

    # --- A5's promise of a workflow input ------------------------------------------------------

    def resolve_inputs(
        self,
        inputs: Sequence[WorkflowInput],
        transfer: TransferProfile | None,
        items: Mapping[Ref, CatalogItem],
        where: str = "/workflow/inputs",
    ) -> ResolvedOutputs:
        outputs: dict[str, ResolvedOutputContract] = {}
        findings: list[DraftFinding] = []
        for given in inputs:
            base = join(where, given.name)
            set_by: dict[str, Layer] = {"checks": "built_in", "facts": "built_in"}
            form = given.form or "text"
            set_by["form"] = "workflow" if given.form else "built_in"
            if given.media_type:
                set_by["media_type"] = "workflow"
            required = True if given.required is None else given.required
            set_by["required"] = "workflow" if given.required is not None else "built_in"
            max_bytes = given.max_bytes
            if max_bytes is not None:
                set_by["max_bytes"] = "workflow"
            elif transfer is not None:
                max_bytes, set_by["max_bytes"] = transfer.inline_limit_bytes, "transfer_profile"
            schema: Schema | None = None
            if given.schema is not None:
                item = items.get(given.schema)
                if item is None:
                    continue  # refused in pass 7: every binding of it is not whole
                document = item.body.get("document")
                schema = Schema(
                    given.schema, item.hash, document if isinstance(document, dict) else {}
                )
                set_by["schema"] = "workflow"
                outside = find_outside_dialect(schema.document)
                if outside:
                    findings.append(
                        write_outside_dialect(str(given.schema), outside, join(base, "schema"))
                    )
                    continue
            elif form == "structured":
                what = f"The `structured` workflow input `{given.name}` has no schema."
                findings.append(_value_missing(join(base, "schema"), what))
                continue
            outputs[given.name] = ResolvedOutputContract(
                stage=Address(""),
                name=given.name,
                profile=None,
                form=form,
                schema=schema,
                media_type=given.media_type,
                required=required,
                max_bytes=max_bytes,
                checks=(),
                digest={},
                facts=(),
                requires=(),
                set_by=set_by,
            )
        return ResolvedOutputs(Address(""), outputs, tuple(findings))

    # --- A5: one edge ----------------------------------------------------------------------------

    def check_edge(
        self,
        promise: ResolvedOutputContract,
        need: Need,
        consumer: EdgeConsumer,
        placement: Placement | None,
    ) -> EdgeResult:
        found: list[DraftFinding] = []
        source = _source_of(promise)
        head = f"Stage `{read_key(need.consumer)}` binds `{source}`."
        both = "Change the producer's output contract, or the consumer's need."
        if need.select is not None:
            document = promise_value_schema(promise)
            if document is None or not allows_pointer(document, need.select):
                what = f"{head} The pointer `{need.select}` cannot exist in its schema."
                why = f"`{source}` promises the schema `{_schema_ref(promise)}`."
                found.append(make_draft("BINDING_UNCOVERED", "select", need.where, what, why, both))
                return EdgeResult(None, (), tuple(found))
            promise = narrow_promise(promise, need.select)
        row = promise.form == "collection"
        for name in need.fields:
            document = promise_value_schema(promise)
            if document is None or not emits_field(document, name, row=row):
                emits = ", ".join(list_properties(document)) if document is not None else "no field"
                what = f"{head} Its schema cannot emit the field `{name}`."
                why = (
                    f"`{source}` promises the schema `{_schema_ref(promise)}`, whose fields are: "
                    f"{emits}."
                )
                found.append(make_draft("BINDING_UNCOVERED", "field", need.where, what, why, both))
        if need.form is not None and need.form != promise.form:
            what = f"{head} Its form is `{promise.form}`; the need asks for `{need.form}`."
            why = f"`{source}` promises the form `{promise.form}`."
            found.append(make_draft("BINDING_UNCOVERED", "form", need.where, what, why, both))
        declared = [f.name for f in promise.facts]
        for name in need.facts:
            if name not in declared:
                what = f"{head} It declares no fact `{name}`."
                why = f"`{source}` declares the facts: {', '.join(declared) or 'none'}."
                found.append(make_draft("BINDING_UNCOVERED", "fact", need.where, what, why, both))
        if (
            need.max_bytes is not None
            and promise.max_bytes is not None
            and promise.max_bytes > need.max_bytes
        ):
            what = (
                f"{head} It promises {promise.max_bytes:,} bytes; the need takes at most "
                f"{need.max_bytes:,}."
            )
            why = f"`{source}` promises at most {promise.max_bytes:,} bytes."
            found.append(make_draft("BINDING_UNCOVERED", "size", need.where, what, why, both))
        if (
            consumer.cells is None
            or promise.max_bytes is None
            or consumer.inline_limit_bytes is None
        ):
            return EdgeResult(None, (), tuple(found))
        return self._place(promise, need, consumer, consumer.cells, placement, found)

    def _place(
        self,
        promise: ResolvedOutputContract,
        need: Need,
        consumer: EdgeConsumer,
        cells: ProviderCells,
        placement: Placement | None,
        found: list[DraftFinding],
    ) -> EdgeResult:
        """A4's placement of one edge on a provider's cells: what each placement's cell allows,
        then the author's placement, or the fixed rule's first workable one, or the refusal."""
        states = _judge_placements(promise, consumer, cells, need, placement)
        if placement is not None and placement not in states.workable:
            found.append(self._refuse_placement(promise, need, consumer, cells, placement, states))
            return EdgeResult(None, states.workable, tuple(found))
        if placement is None and promise.standard and promise.name in {"notes", "trace"}:
            if "reference" not in states.workable:
                return EdgeResult(
                    None,
                    states.workable,
                    (self._refuse_placement(promise, need, consumer, cells, "reference", states),),
                )
            placement = "reference"
        planned = placement if placement is not None else next(iter(states.workable), None)
        if planned is None:
            found.append(self._refuse_every_placement(promise, need, consumer, cells, states))
            return EdgeResult(None, (), tuple(found))
        warnings = self._unstable(cells, planned, states.cell_of, consumer, need)
        return EdgeResult(planned, states.workable, (*found, *warnings))

    def _refuse_placement(
        self,
        promise: ResolvedOutputContract,
        need: Need,
        consumer: EdgeConsumer,
        cells: ProviderCells,
        placement: Placement,
        states: PlacementStates,
    ) -> DraftFinding:
        """The author's placement is not allowed: it does not fit, or its cell is absent or below
        `qualified`."""
        state = states.state[placement]
        name = states.cell_of.get(placement, "")
        if state not in ("does_not_fit", "absent"):
            return self._not_qualified(cells, consumer, need, placement, name, state, None)
        at = join(need.where, "placement")
        edit = Edit("remove", at) if states.workable else None
        text = (
            "Remove `placement`, so that the fixed rule places the input."
            if states.workable
            else "Change the provider, or the promise, so that a placement can hold."
        )
        why = "A placement is used only if it is allowed: it fits, and the provider can do it."
        stage_key = read_key(need.consumer)
        if state == "does_not_fit":
            what = (
                f"Stage `{stage_key}` places `{need.binding}` `{placement}`, and it does not fit: "
                f"{self._why_not_inline(promise, states.inline_limit)}."
            )
            if promise.form == "file" and promise.media_type:
                what = (
                    f"Stage `{stage_key}` cannot include `{need.binding}` "
                    f"(`{promise.media_type}`) in its first message. "
                    f"The model must support this media type and the file must fit "
                    f"the {states.inline_limit:,} byte limit."
                )
            return make_draft("PLACEMENT_NOT_ALLOWED", "does_not_fit", at, what, why, text, edit)
        what = (
            f"Stage `{stage_key}` places `{need.binding}` as a {placement}, and "
            f"`{name_cell(cells, name)}` is `absent`."
        )
        return make_draft("PLACEMENT_NOT_ALLOWED", "provider_cannot", at, what, why, text, edit)

    def _refuse_every_placement(
        self,
        promise: ResolvedOutputContract,
        need: Need,
        consumer: EdgeConsumer,
        cells: ProviderCells,
        states: PlacementStates,
    ) -> DraftFinding:
        """No placement works: the first held below `qualified` is CELL_NOT_QUALIFIED; with none
        held, the edge is not receivable."""
        held = [p for p in ("file", "reference") if states.state[p] not in ("usable", "absent")]
        if held:
            first = held[0]
            other = "reference" if first == "file" else "file"
            tail = (
                f"{self._why_not_inline_short(promise, need)}, and "
                f"`{name_cell(cells, states.cell_of[other])}` is `{states.state[other]}`."
            )
            return self._not_qualified(
                cells, consumer, need, first, states.cell_of[first], states.state[first], tail
            )
        what = (
            f"Stage `{read_key(need.consumer)}` cannot receive `{need.binding}` on provider "
            f"`{name_provider(cells)}`."
        )
        why = (
            f"{self._why_not_inline_short(promise, need)}, "
            f"`{name_cell(cells, states.cell_of['file'])}` "
            f"is `absent` and `{name_cell(cells, 'open_reference')}` is `absent`."
        )
        text = (
            "Place it as a file, bind a part of it with `select`, raise the budget, add a "
            "condense stage, or run the stage on another provider."
        )
        return make_draft("EDGE_NOT_RECEIVABLE", None, need.where, what, why, text)

    @staticmethod
    def _why_not_inline(promise: ResolvedOutputContract, inline_limit: int) -> str:
        if promise.form not in ("text", "structured"):
            return f"it has the form `{promise.form}`"
        return (
            f"it promises {promise.max_bytes:,} bytes, above the inline limit of {inline_limit:,}"
        )

    @staticmethod
    def _why_not_inline_short(promise: ResolvedOutputContract, need: Need) -> str:
        if promise.form not in ("text", "structured"):
            return f"`{need.binding}` has the form `{promise.form}`, so it cannot be placed inline"
        return (
            f"`{need.binding}` promises {promise.max_bytes:,} bytes, above the inline limit, so it "
            "cannot be placed inline"
        )

    @staticmethod
    def _not_qualified(
        cells: ProviderCells,
        consumer: EdgeConsumer,
        need: Need,
        placement: str,
        name: str,
        state: CellState,
        tail: str | None,
    ) -> DraftFinding:
        stage_key = read_key(need.consumer)
        what = (
            f"Stage `{stage_key}` receives `{need.binding}` as a {placement}. Provider "
            f"`{name_provider(cells)}` is not qualified to {CELL_NEEDS[name]}."
        )
        why = f"`{name_cell(cells, name)}` is `{state}` at its pin, not `qualified`."
        if tail is not None:
            why = f"{why} {tail}"
        return make_draft(
            "CELL_NOT_QUALIFIED",
            state,
            consumer.provider_where,
            what,
            why,
            write_fit_remedy(consumer.stage_where, need.consumer),
        )

    @staticmethod
    def _unstable(
        cells: ProviderCells,
        placement: str,
        cell_of: Mapping[str, str],
        consumer: EdgeConsumer,
        need: Need,
    ) -> list[DraftFinding]:
        if placement == "inline":
            return []
        names = [cell_of[placement]]
        if placement in {"file", "both"} and cell_of["file"] == "receive_binary":
            names = ["receive_files", "receive_binary"]
        for name in names:
            stability = read_cell(cells, name).stability
            if stability in UNSTABLE:
                what = (
                    f"Stage `{read_key(need.consumer)}` receives `{need.binding}` as a {placement} "
                    f"on `{name_cell(cells, name)}`, which is `{stability}`."
                )
                why = "A planned placement rests on a cell that is not generally available."
                text = UNSTABLE_TEXT
                return [
                    make_draft(
                        "CELL_NOT_STABLE", stability, consumer.provider_where, what, why, text
                    )
                ]
        return []

    # --- A6
    # ----------------------------------------------------------------------------------------

    def lower_schema(self, schema: Schema, subset: ProviderSchemaSubset) -> LoweredSchema:
        dropped: list[JsonPointer] = []
        document = _lower(schema.document, "", subset.keywords, dropped)
        return LoweredSchema(
            subset.provider, schema.hash, cast(dict[str, object], document), tuple(dropped)
        )


def _lower(node: object, at: str, keep: frozenset[str], dropped: list[JsonPointer]) -> object:
    if not isinstance(node, Mapping):
        return node
    out: dict[str, object] = {}
    for keyword, value in node.items():
        here = f"{at}/{escape(str(keyword))}"
        if keyword not in keep:
            dropped.append(JsonPointer(here))
            continue
        if keyword in ("properties", "$defs") and isinstance(value, Mapping):
            out[keyword] = {
                name: _lower(sub, f"{here}/{escape(str(name))}", keep, dropped)
                for name, sub in value.items()
            }
        elif keyword == "items":
            out[keyword] = _lower(value, here, keep, dropped)
        else:
            out[keyword] = value
    return out


def _schema_ref(promise: ResolvedOutputContract) -> str:
    return str(promise.schema.ref) if promise.schema is not None else "none"


def _value_schema(document: Mapping[str, object], rows: bool) -> Mapping[str, object]:
    if not rows:
        return document
    wrapped: dict[str, object] = {"type": "array", "items": document}
    if "$defs" in document:
        wrapped["$defs"] = document["$defs"]
    return wrapped


def promise_value_schema(promise: ResolvedOutputContract) -> Mapping[str, object] | None:
    if promise.schema is None:
        return None
    document = promise.schema.document
    rows = promise.form == "collection" and (
        promise.array_valued_rows or document.get("type") != "array"
    )
    return _value_schema(document, rows)


def narrow_promise(promise: ResolvedOutputContract, pointer: str) -> ResolvedOutputContract:
    """The promise narrowed to the schema at a `select` pointer: `structured` when that is an
    object or an array, else `text`; the whole output's size; no facts (5.6)."""
    assert promise.schema is not None
    node = find_schema_at(promise_value_schema(promise) or {}, pointer) or {}
    kind = node.get("type")
    kinds = kind if isinstance(kind, list) else [kind]
    structured = (
        any(k in ("object", "array") for k in kinds) or "properties" in node or "items" in node
    )
    defs = promise.schema.document.get("$defs")
    narrowed: dict[str, object] = dict(node)
    if isinstance(defs, Mapping):
        narrowed["$defs"] = defs
    schema = Schema(promise.schema.ref, promise.schema.hash, narrowed)
    return replace(
        promise,
        form="structured" if structured else "text",
        schema=schema,
        facts=(),
        array_valued_rows=False,
    )


def _value_missing(where: str, what: str) -> DraftFinding:
    text = (
        "Write the value on the workflow, the stage, the output or the input, or name a profile "
        "layer that gives it."
    )
    return make_draft("VALUE_MISSING", None, where, what, "", text)


def _no_runner(reason: str, where: str, ref: str) -> DraftFinding:
    what = (
        f"The check `{ref}` has no runner."
        if reason == "no_runner"
        else f"The check `{ref}` has no known-good and known-bad sample."
    )
    why = (
        "Each check has a version, a runner and test cases with a known-good and a known-bad "
        "sample."
    )
    return make_draft(
        "CHECK_NO_RUNNER",
        reason,
        where,
        what,
        why,
        "Name a version of the check that has them, or remove the check.",
    )


def _checks(value: object) -> list[tuple[str, dict[str, object], Literal["block", "warn"], bool]]:
    """Each check as (ref, params, severity, whether params were written), from the author's
    `CheckUse` list or a contract profile's list of mappings."""
    out: list[tuple[str, dict[str, object], Literal["block", "warn"], bool]] = []
    for entry in value if isinstance(value, list | tuple) else ():
        if isinstance(entry, Mapping):
            use, params, severity = entry.get("use"), entry.get("params"), entry.get("severity")
        else:
            use, params, severity = entry.use, entry.params, entry.severity
        if not isinstance(use, str):
            continue
        sev: Literal["block", "warn"] = "warn" if severity == "warn" else "block"
        out.append(
            (use, dict(params) if isinstance(params, Mapping) else {}, sev, params is not None)
        )
    return out


def _facts(value: object) -> tuple[DeclaredFact, ...]:
    out: list[DeclaredFact] = []
    for entry in value if isinstance(value, list | tuple) else ():
        if isinstance(entry, DeclaredFact):
            out.append(entry)
        elif isinstance(entry, Mapping) and all(
            isinstance(entry.get(k), str) for k in ("name", "pointer", "type")
        ):
            out.append(DeclaredFact(entry["name"], entry["pointer"], cast(Any, entry["type"])))
    return tuple(out)


def _plain(value: object) -> object:
    if isinstance(value, DeclaredFact):
        return {"name": value.name, "pointer": value.pointer, "type": value.type}
    return value


def _exact(items: Mapping[Ref, CatalogItem], ref: str) -> str:
    item = items.get(Ref(ref))
    return str(item.ref) if item is not None else ref


def _show(value: object) -> str:
    return (
        value if isinstance(value, str) and value.startswith(("a ", "more ", "`")) else f"`{value}`"
    )


@dataclass
class LayeredOutput:
    """An output's fields over the author's value, the contract profile and the transfer profile,
    with the layer that gave each (A4; SD-165)."""

    given: Mapping[str, object]  # the contract profile's fields
    values: dict[str, object]
    set_by: dict[str, Layer]

    def value(self, name: str) -> object:
        return self.values.get(name)

    def read_field(self, name: str) -> str:
        """The field a finding about a value points at: the author's field when the author wrote
        it, else the output's `profile`, which named the value (A2)."""
        return name if self.set_by.get(name) == "stage" else "profile"


def _layer_fields(
    output: OutputContract, transfer: TransferProfile | None, items: Mapping[Ref, CatalogItem]
) -> LayeredOutput:
    profile = items.get(output.profile) if output.profile is not None else None
    fields = profile.body.get("fields") if profile is not None else None
    given: Mapping[str, object] = fields if isinstance(fields, dict) else {}
    layered = LayeredOutput(given, {}, {})
    if output.profile is not None:
        layered.set_by["profile"] = "stage"
    for name in ("form", "schema", "media_type", "required", "max_bytes", "checks", "facts",
                 "requires", "digest"):  # fmt: skip
        mine = getattr(output, name)
        if mine is not None:
            layered.values[name], layered.set_by[name] = mine, "stage"
        elif name in given:
            layered.values[name], layered.set_by[name] = given[name], "contract_profile"
    if layered.value("required") is None:
        layered.values["required"], layered.set_by["required"] = True, "built_in"
    if layered.value("max_bytes") is None and transfer is not None:
        layered.values["max_bytes"] = transfer.inline_limit_bytes
        layered.set_by["max_bytes"] = "transfer_profile"
    for name in ("checks", "facts", "requires"):  # their default, none, is a built-in one
        layered.set_by.setdefault(name, "built_in")
    return layered


def _open_items(
    output: OutputContract, layered: LayeredOutput, base: JsonPointer
) -> list[DraftFinding]:
    """A4 step 1: an output with no form, and a `structured` or `collection` output with no
    schema, are each the open item VALUE_MISSING."""
    form = layered.value("form")
    if form is None:
        what = f"The output `{output.name}` has no form, and no layer gives one."
        return [_value_missing(join(base, "form"), what)]
    if form in ("structured", "collection") and layered.value("schema") is None:
        what = f"The `{form}` output `{output.name}` has no schema, and no layer gives one."
        return [_value_missing(join(base, "schema"), what)]
    return []


def _schema_of(schema_ref: object, items: Mapping[Ref, CatalogItem]) -> Schema | None:
    item = items.get(Ref(schema_ref)) if isinstance(schema_ref, str) else None
    if item is None or not isinstance(schema_ref, str):
        return None
    document = item.body.get("document")
    return Schema(Ref(schema_ref), item.hash, document if isinstance(document, dict) else {})


def _resolve_checks(
    layered: LayeredOutput, base: JsonPointer, items: Mapping[Ref, CatalogItem]
) -> tuple[list[ResolvedCheck], list[DraftFinding], bool]:
    """A4 step 3: each check's runner and samples, and its `params` against its
    `params_schema`; whether a check's item is missing (refused in pass 7)."""
    checks: list[ResolvedCheck] = []
    found: list[DraftFinding] = []
    by_author = layered.read_field("checks") == "checks"
    for position, (ref, params, severity, has_params) in enumerate(
        _checks(layered.value("checks"))
    ):
        item = items.get(Ref(ref))
        if item is None:
            return checks, found, True
        where_use = join(base, "checks", position, "use") if by_author else join(base, "profile")
        runner, samples = item.body.get("runner"), item.body.get("samples")
        if not runner:
            found.append(_no_runner("no_runner", where_use, ref))
        elif not (isinstance(samples, dict) and "good" in samples and "bad" in samples):
            found.append(_no_runner("no_tests", where_use, ref))
        params_schema = item.body.get("params_schema")
        errors = (
            list(jsonschema.Draft202012Validator(params_schema).iter_errors(params))
            if isinstance(params_schema, dict)
            else []
        )
        if errors:
            at = join(base, "checks", position)
            where = (
                (join(at, "params") if has_params else at) if by_author else join(base, "profile")
            )
            what = f"The check `{ref}` refuses its params: {errors[0].message}."
            why = "A check's `params` are typed by its `params_schema`."
            text = "Write params the check's `params_schema` accepts."
            found.append(make_draft("SCHEMA_INVALID", "bad_value", where, what, why, text))
        checks.append(ResolvedCheck(Ref(ref), item.hash, params, severity))
    return checks, found, False


def _check_facts(
    facts: Sequence[DeclaredFact], schema: Schema, base: JsonPointer, field: str
) -> list[DraftFinding]:
    """A4 step 4: each fact's pointer may exist in the schema, and its type agrees with the
    schema's at its pointer, where the schema gives one."""
    found: list[DraftFinding] = []
    for fact in facts:
        at_fact = join(base, "facts", fact.name)
        node = find_schema_at(schema.document, fact.pointer)
        if node is None:
            where = join(at_fact, "pointer") if field == "facts" else join(base, "profile")
            what = (
                f"The fact `{fact.name}` reads `{fact.pointer}`, which the schema "
                f"`{schema.ref}` shows cannot exist."
            )
            why = "A fact's pointer is checked against the output's schema."
            text = "Point at a value the schema holds."
            found.append(make_draft("SCHEMA_INVALID", "bad_value", where, what, why, text))
        elif compare_fact_type(fact.type, node) is False:
            where = join(at_fact, "type") if field == "facts" else join(base, "profile")
            what = (
                f"The fact `{fact.name}` is `{fact.type}`, and the schema gives "
                f"`{node.get('type')}` at `{fact.pointer}`."
            )
            why = "A fact's type agrees with the schema's type at its pointer."
            text = "Write the type the schema gives."
            found.append(make_draft("SCHEMA_INVALID", "bad_value", where, what, why, text))
    return found
