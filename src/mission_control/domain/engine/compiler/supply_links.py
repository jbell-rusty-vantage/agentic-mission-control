"""Check a published supplier's export against the receiving workflow input (17)."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import TYPE_CHECKING, cast

from mission_control.domain.engine.compiler.base_schema import KEY_PATTERN
from mission_control.domain.engine.compiler.compile_types import (
    Address,
    EdgeConsumer,
    Need,
    ResolvedOutputContract,
    Schema,
)
from mission_control.domain.engine.compiler.findings import make_draft
from mission_control.domain.engine.compiler.manifest_pointer import join
from mission_control.domain.engine.compiler.manifest_types import FORMS, Form, JsonPointer, Ref
from mission_control.domain.engine.compiler.registry.registered_check import StaticFragment

if TYPE_CHECKING:
    from mission_control.domain.engine.compiler.compile_state import Compilation

_KEY = {"type": "string", "pattern": KEY_PATTERN}
_OUTPUT = {
    "oneOf": [
        _KEY,
        {
            "type": "object",
            "required": ["export", "to"],
            "additionalProperties": False,
            "properties": {"export": _KEY, "to": _KEY},
        },
    ]
}
LINKS = StaticFragment(
    owner="17",
    applies_to="manifest",
    document={
        "properties": {
            "links": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["from", "to", "kind", "outputs"],
                    "properties": {
                        "from": _KEY,
                        "to": _KEY,
                        "kind": {"const": "supplies"},
                        "outputs": {"type": "array", "minItems": 1, "items": _OUTPUT},
                        "on": {"enum": ["accepted"]},
                    },
                },
            }
        }
    },
)


def rows(value: object) -> Iterator[dict[str, object]]:
    if isinstance(value, list):
        for row in value:
            if isinstance(row, dict):
                yield row


def endpoint_ref(key: str) -> Ref:
    return Ref(f"workflow:{key}@latest")


def linked_refs(state: Compilation) -> Iterator[tuple[Ref, JsonPointer]]:
    links = state.document.get("links")
    if not isinstance(links, list) or state.manifest is None:
        return
    for i, link in enumerate(links):
        if not isinstance(link, dict):
            continue
        for endpoint in ("from", "to"):
            key = link.get(endpoint)
            if isinstance(key, str) and not (
                endpoint == "to" and key == state.manifest.workflow.key
            ):
                yield endpoint_ref(key), join("/links", i, endpoint)


def schema_for(state: Compilation, port: Mapping[str, object]) -> Schema | None:
    ref = port.get("schema")
    item = state.items.get(Ref(ref)) if isinstance(ref, str) else None
    document = item.body.get("document") if item else None
    if item is not None and isinstance(document, dict):
        return Schema(item.ref, item.hash, document)
    return None


def stage_bindings(stages: object) -> Iterator[dict[str, object]]:
    for stage in rows(stages):
        yield from rows(stage.get("inputs"))
        for key, child in stage.items():
            if key == "stages":
                yield from stage_bindings(child)
            elif isinstance(child, dict) and "stages" in child:
                yield from stage_bindings(child["stages"])


def field_needs(
    state: Compilation, body: Mapping[str, object], port: Mapping[str, object]
) -> Iterator[tuple[JsonPointer | None, tuple[str, ...]]]:
    schema = schema_for(state, port)
    required = schema.document.get("required", []) if schema else []
    if not isinstance(required, list) or not all(isinstance(f, str) for f in required):
        raise ValueError("The receiving schema has invalid required fields.")
    yield None, tuple(required)
    source = f"inputs.{port['name']}"
    for binding in stage_bindings(body.get("stages")):
        alternatives = binding.get("from_any", [])
        collected = binding.get("collect", [])
        if not (
            binding.get("from") == source
            or (isinstance(alternatives, list) and source in alternatives)
            or (isinstance(collected, list) and source in collected)
        ):
            continue
        needs = binding.get("needs", {})
        select = binding.get("select")
        if not isinstance(needs, dict) or (select is not None and not isinstance(select, str)):
            raise ValueError("The receiving binding has invalid needs or selection.")
        fields = needs.get("fields", [])
        if not isinstance(fields, list) or not all(isinstance(f, str) for f in fields):
            raise ValueError("The receiving binding must declare its fields as a list of names.")
        yield JsonPointer(select) if isinstance(select, str) else None, tuple(fields)


def check_mapping(
    state: Compilation,
    supplier: str,
    export: Mapping[str, object],
    destination: Mapping[str, object],
    port: Mapping[str, object],
    where: JsonPointer,
) -> None:
    form = export.get("form")
    schema = schema_for(state, export)
    if not isinstance(form, str) or form not in FORMS or ("schema" in export and schema is None):
        raise ValueError("The published export has an invalid form or unresolved schema.")
    # Placement and size are outside this field-coverage check. Reuse the ordinary
    # edge checker for selection, collection rows and required fields (03 R-03-26).
    promise = ResolvedOutputContract(
        stage=Address(supplier),
        name=str(export["name"]),
        profile=None,
        form=cast(Form, form),
        schema=schema,
        media_type=None,
        required=True,
        max_bytes=None,
        checks=(),
        digest={},
        facts=(),
        requires=(),
        set_by={},
    )
    address = Address(str(port["name"]))
    consumer = EdgeConsumer(address, "workflow", None, None, where, where)
    for select, fields in field_needs(state, destination, port):
        need = Need(
            address,
            str(port["name"]),
            where,
            "from",
            (),
            select,
            fields,
            None,
            (),
            None,
            None,
            True,
        )
        for finding in state.resolver.check_edge(promise, need, consumer, None).findings:
            state.add(finding, step=9)


def check_supply_links(state: Compilation) -> None:
    links = state.document.get("links")
    workflow = state.document.get("workflow")
    if not isinstance(links, list) or not isinstance(workflow, dict):
        return
    for i, link in enumerate(links):
        if not isinstance(link, dict) or link.get("kind") != "supplies":
            continue
        supplier = state.items.get(endpoint_ref(str(link.get("from"))))
        receiver = state.items.get(endpoint_ref(str(link.get("to"))))
        destination = (
            workflow
            if link.get("to") == workflow.get("key")
            else receiver.body
            if receiver
            else None
        )
        bindings = link.get("outputs")
        if supplier is None or destination is None or not isinstance(bindings, list):
            continue  # Schema or reference resolution reports the missing endpoint.
        exports = {
            r["name"]: r
            for r in rows(supplier.body.get("exports"))
            if isinstance(r.get("name"), str)
        }
        inputs = {
            r["name"]: r for r in rows(destination.get("inputs")) if isinstance(r.get("name"), str)
        }
        for index, binding in enumerate(bindings):
            export, target = (
                (binding.get("export"), binding.get("to"))
                if isinstance(binding, dict)
                else (binding, binding)
            )
            if not isinstance(export, str) or not isinstance(target, str):
                continue
            where = join("/links", i, "outputs", index)
            if export not in exports or target not in inputs:
                state.add(
                    make_draft(
                        "SCHEMA_INVALID",
                        "bad_value",
                        where,
                        "The binding names an absent export or receiving input.",
                        "A supplies link binds declared endpoints.",
                        "Use a declared export and input.",
                    ),
                    step=9,
                )
                continue
            try:
                check_mapping(
                    state, str(link["from"]), exports[export], destination, inputs[target], where
                )
            except ValueError as error:
                state.add(
                    make_draft(
                        "SCHEMA_INVALID",
                        "bad_value",
                        where,
                        str(error),
                        "The pinned workflow signatures must describe valid bindings.",
                        "Correct the published signature and pin the corrected revision.",
                    ),
                    step=9,
                )
