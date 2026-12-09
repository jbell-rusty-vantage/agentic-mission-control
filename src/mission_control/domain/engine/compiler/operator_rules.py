"""Check named operator bindings and parameter types against the pinned definition."""

from collections.abc import Mapping, Sequence
from typing import Any, ClassVar, Literal

from jsonschema import Draft202012Validator

from mission_control.domain.engine.compiler.accepted_names import find_item
from mission_control.domain.engine.compiler.compile_types import (
    CodeEntry,
    CompileWorld,
    ResolvedGraph,
    ResolvedOutputContract,
    ResolvedStage,
)
from mission_control.domain.engine.compiler.contracts.contract_resolver import promise_value_schema
from mission_control.domain.engine.compiler.contracts.schema_dialect import find_schema_at
from mission_control.domain.engine.compiler.findings import DraftFinding, Remedy
from mission_control.domain.engine.compiler.manifest_pointer import join
from mission_control.domain.engine.compiler.manifest_types import JsonPointer, Ref

OPERATOR_INVALID = CodeEntry(
    "OPERATOR_INVALID",
    "refusal",
    "12-kinds-of-stage",
    ("params", "inputs", "outputs"),
    "fixable",
    False,
    "An operator declaration is incompatible with its pinned catalog contract.",
    "Use the pinned input, parameter and result field names and compatible types.",
)


def _schema_of(contract: ResolvedOutputContract) -> Mapping[str, Any]:
    document = promise_value_schema(contract)
    if contract.form == "collection":
        return document or {"type": "array"}
    if contract.form == "structured":
        return document or {}
    if contract.form == "text":
        return {"type": "string"}
    return {"type": "binary"}


def _types(schema: Mapping[str, Any]) -> set[str]:
    declared = schema.get("type")
    types = {declared} if isinstance(declared, str) else set(declared or ())
    if "number" in types:
        types.add("integer")
    return types


def _incompatible(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    a, b = _types(left), _types(right)
    if a and b and a.isdisjoint(b):
        return True
    if a == b == {"array"}:
        l_item, r_item = left.get("items"), right.get("items")
        if isinstance(l_item, Mapping) and isinstance(r_item, Mapping):
            return _incompatible(l_item, r_item)
    return False


# The params that name a field of each input row, and what the operator needs that field to be
# (operators.py reads them with `_get`/`_keys`): a non-null scalar, a string, a number, or a list
# of non-empty string IDs. `[]` marks a list of objects whose `field` names the row field.
_ROW_FIELDS: Mapping[str, tuple[tuple[str, str], ...]] = {
    "count_support": (("claim_key", "scalar"), ("value_key", "scalar"), ("evidence_key", "ids")),
    "dedupe": (("key", "scalar"),),
    "group_by": (("key", "scalar"),),
    "packetize": (("key", "scalar"),),
    "select_best": (("score", "number"),),
    "vote": (("field", "string"),),
    "normalize": (("field", "string"),),
    "coverage_check": (("subject_key", "scalar"),),
    "top_k": (("by[]", "scalar"),),
    "sort": (("by[]", "scalar"),),
    "select": (("fields[]", "any"),),
    "agreement_check": (("fields[]", "any"),),
}
_NEEDS = {
    "scalar": "a non-null scalar (not an object or a list)",
    "string": "a string",
    "number": "a number",
    "ids": "a list of non-empty string IDs",
    "any": "present in every row",
}


def _field_schema(row: Mapping[str, Any], path: str) -> tuple[Mapping[str, Any] | None, bool]:
    """The schema of `path` (a key, or a JSON pointer) inside a row schema, and whether the row
    schema says for certain that the field is absent (a closed object without it)."""
    tokens = (
        [path]
        if not path.startswith("/")
        else [t.replace("~1", "/").replace("~0", "~") for t in path[1:].split("/")]
    )
    node: Mapping[str, Any] = row
    for token in tokens:
        props = node.get("properties")
        if isinstance(props, Mapping) and isinstance(props.get(token), Mapping):
            node = props[token]
        elif (
            node.get("type") == "array"
            and token.isdigit()
            and isinstance(node.get("items"), Mapping)
        ):
            node = node["items"]
        else:
            return None, node.get("additionalProperties") is False
    return node, False


def _fits(schema: Mapping[str, Any], need: str) -> bool:
    types = _types(schema)
    if not types:
        return True  # an untyped field: the dialect leaves it to the run
    if need == "scalar":
        return not types <= {"object", "array", "null"}
    if need == "string":
        return "string" in types
    if need == "number":
        return bool(types & {"number", "integer"})
    if need == "ids":
        items = schema.get("items")
        return "array" in types and isinstance(items, Mapping) and _types(items) <= {"string"}
    return True


def _row_field_findings(stage: ResolvedStage, implementation: str, refuse: Any) -> None:
    """Each param that names a row field, held to the schema of the rows bound to `rows`: the
    field exists (when the row schema is closed) and has the type the operator needs. A mismatch
    here would otherwise fail only at run time, after the paid stages before it."""
    roles = _ROW_FIELDS.get(implementation)
    params = stage.decl.kind_fields.get("params")
    if not roles or not isinstance(params, Mapping):
        return
    rows = [n for n in stage.needs if n.binding == "rows" and n.binding_form != "collect"]
    sources = [s for need in rows for s in need.sources if s.promise is not None]
    for source in sources:
        promise = source.promise
        if promise is None:
            continue
        whole = _schema_of(promise)
        row = whole.get("items") if isinstance(whole, Mapping) else None
        if not isinstance(row, Mapping) or not row:
            continue
        schema_ref = promise.schema.ref if promise.schema else source.source
        for spec, need in roles:
            name, _, many = spec.partition("[")
            value = params.get(name)
            if many:
                entries = value if isinstance(value, list) else []
                named = [
                    (
                        join(
                            stage.where,
                            "params",
                            name,
                            i,
                            *(("field",) if isinstance(e, Mapping) else ()),
                        ),
                        e.get("field") if isinstance(e, Mapping) else e,
                    )
                    for i, e in enumerate(entries)
                ]
            else:
                named = [(join(stage.where, "params", name), value)]
            for where, path in named:
                if not isinstance(path, str) or not path:
                    continue
                field, absent = _field_schema(row, path)
                if field is None and absent:
                    refuse(
                        "params",
                        where,
                        f"`{name}` names `{path}`, which the rows of `{source.source}` "
                        f"(`{schema_ref}`) do not have.",
                        f"Name a field of `{schema_ref}`: "
                        + ", ".join(f"`{k}`" for k in (row.get("properties") or {})),
                    )
                elif field is not None and not _fits(field, need):
                    refuse(
                        "params",
                        where,
                        f"`{name}` names `{path}`, which is {_shown(field)} in the rows of "
                        f"`{source.source}` (`{schema_ref}`); `{implementation}` needs "
                        f"{_NEEDS[need]}.",
                        f"Name a field that is {_NEEDS[need]}, or have the producer submit rows "
                        f"whose `{path}` is {_NEEDS[need]}.",
                    )


def _shown(schema: Mapping[str, Any]) -> str:
    types = sorted(_types(schema))
    items = schema.get("items")
    if types == ["array"] and isinstance(items, Mapping) and _types(items):
        return f"a list of {'/'.join(sorted(_types(items)))}"
    return "/".join(types) or "untyped"


def _findings(stage: ResolvedStage, body: Mapping[str, Any]) -> list[DraftFinding]:
    findings = []

    def refuse(reason: str, where: JsonPointer, message: str, text: str | None = None) -> None:
        findings.append(
            DraftFinding(
                OPERATOR_INVALID.code,
                reason,
                where,
                message,
                OPERATOR_INVALID.meaning,
                Remedy(text or OPERATOR_INVALID.what_to_change),
            )
        )

    params = stage.decl.kind_fields.get("params", {})
    for error in Draft202012Validator(body["params_schema"]).iter_errors(params):
        refuse("params", join(stage.where, "params", *error.absolute_path), error.message)

    schema = body["input_schema"]
    fields = schema.get("properties", {})
    bindings = {binding.name for binding in stage.decl.inputs}
    for name in schema.get("required", []):
        if name not in bindings:
            refuse(
                "inputs", join(stage.where, "inputs"), f"Missing required operator input {name!r}."
            )
    if (
        not schema.get("minProperties", 0)
        <= len(bindings)
        <= schema.get("maxProperties", len(bindings))
    ):
        refuse("inputs", join(stage.where, "inputs"), "Incorrect number of named inputs.")
    for name in sorted(bindings - fields.keys()):
        if schema.get("additionalProperties") is False:
            refuse(
                "inputs", join(stage.where, "inputs", name), f"Undeclared operator input {name!r}."
            )
    for need in stage.needs:
        expected = fields.get(need.binding)
        if not isinstance(expected, Mapping):
            continue
        source_schemas = [_schema_of(source.promise) for source in need.sources if source.promise]
        if need.select is not None:
            source_schemas = [
                find_schema_at(schema, need.select) or {} for schema in source_schemas
            ]
        if need.binding_form == "collect":
            # Collected entries may include disposition rows as well as the source values.
            source_schemas = [{"type": "array"}]
        if any(_incompatible(source, expected) for source in source_schemas):
            refuse(
                "inputs",
                need.where,
                f"The source type is incompatible with input {need.binding!r}.",
            )
    _row_field_findings(stage, str(body["implementation"]), refuse)
    result = body["result_schema"]
    properties = result.get("properties", {})
    for contract in stage.outputs.outputs.values():
        if contract.standard:
            continue
        name = contract.name
        if name not in properties and result.get("additionalProperties") is False:
            refuse(
                "outputs",
                join(stage.where, "outputs", name),
                f"Undeclared operator result {name!r}.",
            )
        elif name in properties and _incompatible(properties[name], _schema_of(contract)):
            refuse(
                "outputs",
                join(stage.where, "outputs", name),
                f"Output {name!r} has an incompatible type.",
            )
    return findings


class OperatorRules:
    owner = OPERATOR_INVALID.owner
    name = "operator_contract"
    phase: ClassVar[Literal["compile"]] = "compile"
    codes = (OPERATOR_INVALID.code,)

    def lookup_keys(self, document: Mapping[str, object], world: CompileWorld) -> Sequence[str]:
        return ()

    def run(self, graph: ResolvedGraph, world: CompileWorld) -> Sequence[DraftFinding]:
        findings = []
        for stage in graph.stages.values():
            if stage.decl.kind != "operator":
                continue
            ref = stage.decl.kind_fields.get("operator")
            item = find_item(world, Ref(ref)) if isinstance(ref, str) else None
            if item and item.body.get("implementation"):
                findings.extend(_findings(stage, item.body))
        return findings
