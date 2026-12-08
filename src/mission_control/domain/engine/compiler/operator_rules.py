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


def _findings(stage: ResolvedStage, body: Mapping[str, Any]) -> list[DraftFinding]:
    findings = []

    def refuse(reason: str, where: JsonPointer, message: str) -> None:
        findings.append(
            DraftFinding(
                OPERATOR_INVALID.code,
                reason,
                where,
                message,
                OPERATOR_INVALID.meaning,
                Remedy(OPERATOR_INVALID.what_to_change),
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
