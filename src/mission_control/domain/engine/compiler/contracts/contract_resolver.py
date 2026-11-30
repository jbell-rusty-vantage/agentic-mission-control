"""The Contract resolver (03, 7.2; A4 to A6): resolve a stage's output contracts and the workflow's
inputs' promises, check one edge, lower a schema for a provider.

It is pure, knows no kind and reads a provider only as `ProviderCells` and `ProviderSchemaSubset`.
It returns draft findings, which the compiler completes (7.4). `items` are the resolved catalog
items by the ref as written, from pass 7.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any, Literal, cast

import jsonschema

from mission_control.domain.engine.compiler.compile_types import (
    Address,
    CatalogItem,
    Cell,
    ContractProfile,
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
    may_emit,
    outside_dialect,
    pointer_may_exist,
    properties_of,
    schema_at,
    type_agrees,
)
from mission_control.domain.engine.compiler.findings import DraftFinding, Edit, Remedy
from mission_control.domain.engine.compiler.manifest_pointer import join
from mission_control.domain.engine.compiler.manifest_types import (
    DeclaredFact,
    Form,
    JsonPointer,
    OutputContract,
    Placement,
    Ref,
    StageDecl,
    WorkflowInput,
)

CellState = str  # "usable", "absent", "does_not_fit", or a proof state below `qualified`
PROOF_ORDER = ("not_read", "documented", "implemented", "tested", "integrated")
CELL_NEEDS = {
    "receive_files": "receive files",
    "receive_binary": "receive binary files",
    "open_reference": "open a reference",
}
PLACEMENTS: tuple[Placement, ...] = ("inline", "file", "reference")
LOOSENED_WHY = "A contract may tighten a profile, never loosen it."


def absent_cell(name: str) -> Cell:
    """The cell a provider's rows lack: `absent`, with no enforcement (A5)."""
    return Cell(name, "absent", "not_read", True, None, "ga", None)


def cell(cells: ProviderCells, name: str) -> Cell:
    return cells.cells.get(name) or absent_cell(name)


def provider_name(cells: ProviderCells) -> str:
    """`provider:<id>`, the provider without its version, as a finding names it."""
    return str(cells.provider).split("@", 1)[0]


def cell_ref(cells: ProviderCells, name: str) -> str:
    return f"cell:{provider_name(cells).split(':', 1)[-1]}/{name}"


def cell_state(cells: ProviderCells, name: str) -> CellState:
    c = cell(cells, name)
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


def _draft(
    code: str,
    reason: str | None,
    where: str,
    what: str,
    why: str,
    text: str,
    edit: Edit | None = None,
) -> DraftFinding:
    return DraftFinding(code, reason, JsonPointer(where), what, why, Remedy(text, edit))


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
                what = (
                    f"The fact `{fact.name}` is declared by the outputs `{first}` and "
                    f"`{output.name}` of one stage."
                )
                why = "A fact is read as `<stage key>.<fact>`, so its name is unique in its stage."
                return _draft("KEY_DUPLICATE", "fact", where, what, why, "Rename one of them.")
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
        found: list[DraftFinding] = []
        profile: ContractProfile | None = None
        if output.profile is not None:
            item = items.get(output.profile)
            if item is None:  # refused in pass 7: the output is not whole
                return None, []
            fields = item.body.get("fields")
            profile = ContractProfile(
                item.ref, item.hash, fields if isinstance(fields, dict) else {}
            )
        given = profile.fields if profile is not None else {}
        set_by: dict[str, Layer] = {}
        if output.profile is not None:
            set_by["profile"] = "stage"

        def take(name: str, mine: object) -> object:
            if mine is not None:
                set_by[name] = "stage"
                return mine
            if name in given:
                set_by[name] = "contract_profile"
                return given[name]
            return None

        form = take("form", output.form)
        schema_ref = take("schema", output.schema)
        media_type = take("media_type", output.media_type)
        required = take("required", output.required)
        if required is None:
            required, set_by["required"] = True, "built_in"
        max_bytes = take("max_bytes", output.max_bytes)
        if max_bytes is None and transfer is not None:
            max_bytes, set_by["max_bytes"] = transfer.inline_limit_bytes, "transfer_profile"
        checks_written = take("checks", output.checks)
        facts_written = take("facts", output.facts)
        requires = take("requires", output.requires)
        for name in ("checks", "facts", "requires"):  # their default, none, is a built-in one
            set_by.setdefault(name, "built_in")
        digest = take("digest", output.digest)

        # The table of A4: what loosening means.
        found += self._loosened(output, given, items, base)

        # Step 1: open items.
        if form is None:
            what = f"The output `{output.name}` has no form, and no layer gives one."
            found.append(_value_missing(join(base, "form"), what))
        elif form in ("structured", "collection") and schema_ref is None:
            what = f"The `{form}` output `{output.name}` has no schema, and no layer gives one."
            found.append(_value_missing(join(base, "schema"), what))

        schema: Schema | None = None
        if isinstance(schema_ref, str):
            item = items.get(Ref(schema_ref))
            if item is not None:
                document = item.body.get("document")
                schema = Schema(
                    Ref(schema_ref), item.hash, document if isinstance(document, dict) else {}
                )
        schema_field = "schema" if set_by.get("schema") == "stage" else "profile"
        # Step 2: the dialect.
        if schema is not None:
            outside = outside_dialect(schema.document)
            if outside:
                listed = ", ".join(f"`{k}` at `{p}`" for k, p in outside)
                found.append(
                    _draft(
                        "SCHEMA_OUTSIDE_DIALECT",
                        None,
                        join(base, schema_field),
                        f"The schema `{schema_ref}` uses {listed}, outside the dialect.",
                        "A keyword outside the dialect is refused by name at compile, never "
                        "guessed at.",
                        "Write the schema inside the dialect of section 5.7.",
                    )
                )
        # Step 3: checks.
        checks: list[ResolvedCheck] = []
        check_field = "checks" if set_by.get("checks") == "stage" else "profile"
        for position, use in enumerate(_checks(checks_written)):
            ref, params, severity, has_params = use
            item = items.get(Ref(ref))
            if item is None:
                return None, found
            where_use = (
                join(base, "checks", position, "use")
                if check_field == "checks"
                else join(base, "profile")
            )
            runner = item.body.get("runner")
            samples = item.body.get("samples")
            if not runner:
                found.append(_no_runner("no_runner", where_use, ref))
            elif not (isinstance(samples, dict) and "good" in samples and "bad" in samples):
                found.append(_no_runner("no_tests", where_use, ref))
            params_schema = item.body.get("params_schema")
            if isinstance(params_schema, dict):
                errors = list(jsonschema.Draft202012Validator(params_schema).iter_errors(params))
                if errors:
                    at = join(base, "checks", position)
                    where = join(at, "params") if has_params else at
                    if check_field != "checks":
                        where = join(base, "profile")
                    what = f"The check `{ref}` refuses its params: {errors[0].message}."
                    why = "A check's `params` are typed by its `params_schema`."
                    text = "Write params the check's `params_schema` accepts."
                    found.append(_draft("SCHEMA_INVALID", "bad_value", where, what, why, text))
            checks.append(ResolvedCheck(Ref(ref), item.hash, params, severity))
        # Step 4: facts against the schema.
        facts = _facts(facts_written)
        fact_field = "facts" if set_by.get("facts") == "stage" else "profile"
        if schema is not None:
            for fact in facts:
                at_fact = join(base, "facts", fact.name)
                node = schema_at(schema.document, fact.pointer)
                if not pointer_may_exist(schema.document, fact.pointer) or node is None:
                    where = (
                        join(at_fact, "pointer") if fact_field == "facts" else join(base, "profile")
                    )
                    what = (
                        f"The fact `{fact.name}` reads `{fact.pointer}`, which the schema "
                        f"`{schema_ref}` shows cannot exist."
                    )
                    why = "A fact's pointer is checked against the output's schema."
                    found.append(
                        _draft(
                            "SCHEMA_INVALID",
                            "bad_value",
                            where,
                            what,
                            why,
                            "Point at a value the schema holds.",
                        )
                    )
                    continue
                if type_agrees(fact.type, node) is False:
                    where = (
                        join(at_fact, "type") if fact_field == "facts" else join(base, "profile")
                    )
                    what = (
                        f"The fact `{fact.name}` is `{fact.type}`, and the schema gives "
                        f"`{node.get('type')}` at `{fact.pointer}`."
                    )
                    why = "A fact's type agrees with the schema's type at its pointer."
                    found.append(
                        _draft(
                            "SCHEMA_INVALID",
                            "bad_value",
                            where,
                            what,
                            why,
                            "Write the type the schema gives.",
                        )
                    )
        if found or form is None:
            return None, found
        resolved = ResolvedOutputContract(
            stage=address,
            name=output.name,
            profile=output.profile,
            form=cast(Form, form),
            schema=schema,
            media_type=media_type if isinstance(media_type, str) else None,
            required=bool(required),
            max_bytes=max_bytes if isinstance(max_bytes, int) else None,
            checks=tuple(checks),
            digest=digest if isinstance(digest, dict) else {},
            facts=facts,
            requires=tuple(requires) if isinstance(requires, list | tuple) else (),
            set_by=set_by,
        )
        return resolved, []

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
                _draft(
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
                outside = outside_dialect(schema.document)
                if outside:
                    listed = ", ".join(f"`{k}` at `{p}`" for k, p in outside)
                    findings.append(
                        _draft(
                            "SCHEMA_OUTSIDE_DIALECT",
                            None,
                            join(base, "schema"),
                            f"The schema `{given.schema}` uses {listed}, outside the dialect.",
                            "A keyword outside the dialect is refused by name at compile, never "
                            "guessed at.",
                            "Write the schema inside the dialect of section 5.7.",
                        )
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
                media_type=None,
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
        head = f"Stage `{_key(need.consumer)}` binds `{source}`."
        both = "Change the producer's output contract, or the consumer's need."
        if need.select is not None:
            document = promise.schema.document if promise.schema is not None else None
            if document is None or not pointer_may_exist(document, need.select):
                what = f"{head} The pointer `{need.select}` cannot exist in its schema."
                why = f"`{source}` promises the schema `{_schema_ref(promise)}`."
                found.append(_draft("BINDING_UNCOVERED", "select", need.where, what, why, both))
                return EdgeResult(None, (), tuple(found))
            promise = _narrow(promise, need.select)
        row = promise.form == "collection"
        for name in need.fields:
            document = promise.schema.document if promise.schema is not None else None
            if document is None or not may_emit(document, name, row=row):
                emits = ", ".join(properties_of(document)) if document is not None else "no field"
                what = f"{head} Its schema cannot emit the field `{name}`."
                why = (
                    f"`{source}` promises the schema `{_schema_ref(promise)}`, whose fields are: "
                    f"{emits}."
                )
                found.append(_draft("BINDING_UNCOVERED", "field", need.where, what, why, both))
        if need.form is not None and need.form != promise.form:
            what = f"{head} Its form is `{promise.form}`; the need asks for `{need.form}`."
            why = f"`{source}` promises the form `{promise.form}`."
            found.append(_draft("BINDING_UNCOVERED", "form", need.where, what, why, both))
        declared = [f.name for f in promise.facts]
        for name in need.facts:
            if name not in declared:
                what = f"{head} It declares no fact `{name}`."
                why = f"`{source}` declares the facts: {', '.join(declared) or 'none'}."
                found.append(_draft("BINDING_UNCOVERED", "fact", need.where, what, why, both))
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
            found.append(_draft("BINDING_UNCOVERED", "size", need.where, what, why, both))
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
        assert promise.max_bytes is not None and consumer.inline_limit_bytes is not None
        ceiling = cell(cells, "inline_ceiling").limit
        inline_limit = (
            consumer.inline_limit_bytes
            if ceiling is None
            else min(consumer.inline_limit_bytes, ceiling)
        )
        binary = promise.form == "file" and not (promise.media_type or "").startswith("text/")
        file_cell = "receive_files"
        file_state = cell_state(cells, "receive_files")
        if binary:
            binary_state = cell_state(cells, "receive_binary")
            if _worst(file_state, binary_state) != file_state:
                file_cell, file_state = "receive_binary", binary_state
        fits = promise.form in ("text", "structured") and promise.max_bytes <= inline_limit
        state: dict[str, CellState] = {
            "inline": "usable" if fits else "does_not_fit",
            "file": file_state,
            "reference": cell_state(cells, "open_reference"),
        }
        cell_of = {"file": file_cell, "reference": "open_reference"}
        workable = tuple(p for p in PLACEMENTS if state[p] == "usable")
        warnings: list[DraftFinding] = []
        stage_key = _key(need.consumer)
        if placement is not None:
            if placement in workable:
                warnings += self._unstable(cells, placement, cell_of, consumer, need)
                return EdgeResult(placement, workable, (*found, *warnings))
            at = join(need.where, "placement")
            edit = Edit("remove", at) if workable else None
            text = (
                "Remove `placement`, so that the fixed rule places the input."
                if workable
                else "Change the provider, or the promise, so that a placement can hold."
            )
            why_place = (
                "A placement is used only if it is allowed: it fits, and the provider can do it."
            )
            if state[placement] == "does_not_fit":
                what = (
                    f"Stage `{stage_key}` places `{need.binding}` `inline`, and it does not fit: "
                    f"{self._why_not_inline(promise, inline_limit)}."
                )
                found.append(
                    _draft("PLACEMENT_NOT_ALLOWED", "does_not_fit", at, what, why_place, text, edit)
                )
            elif state[placement] == "absent":
                name = cell_of[placement]
                what = (
                    f"Stage `{stage_key}` places `{need.binding}` as a {placement}, and "
                    f"`{cell_ref(cells, name)}` is `absent`."
                )
                found.append(
                    _draft(
                        "PLACEMENT_NOT_ALLOWED", "provider_cannot", at, what, why_place, text, edit
                    )
                )
            else:
                name = cell_of[placement]
                found.append(
                    self._not_qualified(
                        cells, consumer, need, placement, name, state[placement], None
                    )
                )
            return EdgeResult(None, workable, tuple(found))
        if workable:
            planned = workable[0]
            warnings += self._unstable(cells, planned, cell_of, consumer, need)
            return EdgeResult(planned, workable, (*found, *warnings))
        held = [p for p in ("file", "reference") if state[p] not in ("usable", "absent")]
        if held:
            first = held[0]
            other = "reference" if first == "file" else "file"
            tail = (
                f"{self._why_not_inline_short(promise, need)}, and "
                f"`{cell_ref(cells, cell_of[other])}` "
                f"is `{state[other]}`."
            )
            found.append(
                self._not_qualified(
                    cells, consumer, need, first, cell_of[first], state[first], tail
                )
            )
        else:
            what = (
                f"Stage `{stage_key}` cannot receive `{need.binding}` on provider "
                f"`{provider_name(cells)}`."
            )
            why = (
                f"{self._why_not_inline_short(promise, need)}, "
                f"`{cell_ref(cells, cell_of['file'])}` "
                f"is `absent` and `{cell_ref(cells, 'open_reference')}` is `absent`."
            )
            text = (
                "Place it as a file, bind a part of it with `select`, raise the budget, add a "
                "condense stage, or run the stage on another provider."
            )
            found.append(_draft("EDGE_NOT_RECEIVABLE", None, need.where, what, why, text))
        return EdgeResult(None, (), tuple(found))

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
        stage_key = _key(need.consumer)
        what = (
            f"Stage `{stage_key}` receives `{need.binding}` as a {placement}. Provider "
            f"`{provider_name(cells)}` is not qualified to {CELL_NEEDS[name]}."
        )
        why = f"`{cell_ref(cells, name)}` is `{state}` at its pin, not `qualified`."
        if tail is not None:
            why = f"{why} {tail}"
        return _draft(
            "CELL_NOT_QUALIFIED",
            state,
            consumer.provider_where,
            what,
            why,
            fit_remedy(consumer, stage_key),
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
        if placement == "file" and cell_of["file"] == "receive_binary":
            names = ["receive_files", "receive_binary"]
        for name in names:
            stability = cell(cells, name).stability
            if stability in ("beta", "preview"):
                what = (
                    f"Stage `{_key(need.consumer)}` receives `{need.binding}` as a {placement} on "
                    f"`{cell_ref(cells, name)}`, which is `{stability}`."
                )
                why = "A planned placement rests on a cell that is not generally available."
                text = "A line on the launch plan; a launch policy may refuse it."
                return [
                    _draft("CELL_NOT_STABLE", stability, consumer.provider_where, what, why, text)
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
        here = f"{at}/{str(keyword).replace('~', '~0').replace('/', '~1')}"
        if keyword not in keep:
            dropped.append(JsonPointer(here))
            continue
        if keyword in ("properties", "$defs") and isinstance(value, Mapping):
            out[keyword] = {
                name: _lower(
                    sub, f"{here}/{str(name).replace('~', '~0').replace('/', '~1')}", keep, dropped
                )
                for name, sub in value.items()
            }
        elif keyword == "items":
            out[keyword] = _lower(value, here, keep, dropped)
        else:
            out[keyword] = value
    return out


def fit_remedy(consumer: EdgeConsumer, stage_key: str) -> str:
    stage_pointer = consumer.provider_where
    for suffix in ("/environment/provider",):
        if stage_pointer.endswith(suffix) and "/stages/" in stage_pointer:
            stage_pointer = JsonPointer(stage_pointer[: -len(suffix)])
    if "/stages/" not in stage_pointer:
        stage_pointer = JsonPointer(f"/workflow/stages/{stage_key}")
    return (
        f"Run `fit {stage_pointer}` to see which providers pass, or run `{stage_key}` on one of "
        "them."
    )


def _key(address: str) -> str:
    return address.rsplit("/", 1)[-1]


def _schema_ref(promise: ResolvedOutputContract) -> str:
    return str(promise.schema.ref) if promise.schema is not None else "none"


def _narrow(promise: ResolvedOutputContract, pointer: str) -> ResolvedOutputContract:
    """The promise narrowed to the schema at a `select` pointer: `structured` when that is an
    object or an array, else `text`; the whole output's size; no facts (5.6)."""
    assert promise.schema is not None
    node = schema_at(promise.schema.document, pointer) or {}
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
    return replace(promise, form="structured" if structured else "text", schema=schema, facts=())


def _value_missing(where: str, what: str) -> DraftFinding:
    text = (
        "Write the value on the workflow, the stage, the output or the input, or name a profile "
        "layer that gives it."
    )
    return _draft("VALUE_MISSING", None, where, what, "", text)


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
    return _draft(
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
