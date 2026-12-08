"""Chapter 12 map and operator declarations and Chapter 13 projection contracts."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace

from mission_control.domain.engine.canonical_json import write_canonical
from mission_control.domain.engine.compiler.compile_state import Compilation, PlannedStage
from mission_control.domain.engine.compiler.compile_types import (
    Address,
    FragmentReference,
    KindEntry,
    ResolvedOutputContract,
)
from mission_control.domain.engine.compiler.manifest_parse import to_stages
from mission_control.domain.engine.compiler.manifest_types import Form, StageDecl
from mission_control.domain.engine.compiler.registry.compiler_registries import CompilerRegistries
from mission_control.domain.engine.compiler.registry.registered_check import StaticFragment

OWNER = "12-kinds-of-stage"
POSITIVE = {"type": "integer", "minimum": 1}
SOURCE = {"type": "string", "pattern": r"^[a-zA-Z_][a-zA-Z0-9_-]*\.[a-zA-Z_][a-zA-Z0-9_-]*$"}


def variant(key: str, value: dict[str, object]) -> dict[str, object]:
    return {
        "type": "object",
        "required": [key],
        "additionalProperties": False,
        "properties": {key: value},
    }


MAP = StaticFragment(
    OWNER,
    "kind:map",
    {
        "required": ["over", "body", "max_items"],
        "properties": {
            "over": {
                "oneOf": [
                    SOURCE,
                    {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "required": ["key"],
                            "properties": {"key": {"type": "string", "minLength": 1}},
                        },
                    },
                ]
            },
            "body": {"type": "array", "minItems": 1, "items": {"$ref": "#/$defs/stage"}},
            "max_items": POSITIVE,
            "max_concurrency": POSITIVE,
            "complete_when": {
                "oneOf": [
                    {"enum": ["all", "first_accepted"]},
                    variant("quorum", POSITIVE),
                    variant("deadline", {"type": "string", "pattern": "^[1-9][0-9]*(ms|s|m|h|d)$"}),
                ]
            },
            "tolerate_failures": {
                "oneOf": [
                    {"type": "integer", "minimum": 0},
                    variant("percent", {"type": "integer", "minimum": 0, "maximum": 100}),
                ]
            },
            "surplus": {"enum": ["cancel", "finish"]},
            "isolation": {"const": "always"},
            "stagger": {"type": "boolean"},
            "own_scope": {"type": "boolean"},
        },
    },
    references=(FragmentReference("over", "output"),),
    body="body",
)

OPERATOR = StaticFragment(
    OWNER,
    "kind:operator",
    {
        "required": ["operator"],
        "properties": {
            "operator": {
                "type": "string",
                "pattern": "^operator:[a-z][a-z0-9_-]*@([0-9][0-9a-z.]*|latest)$",
            },
            "params": {"type": "object"},
        },
    },
    references=(
        FragmentReference("operator", "catalog_item"),
        FragmentReference("params/schema", "catalog_item"),
    ),
    needs_output=True,
)


def register_maps(registries: CompilerRegistries) -> None:
    from mission_control.domain.engine.compiler.effect_contracts import (
        EFFECT_RESULT_INVALID,
        EffectContract,
    )
    from mission_control.domain.engine.compiler.loop_contracts import PAIR
    from mission_control.domain.engine.compiler.operator_rules import (
        OPERATOR_INVALID,
        OperatorRules,
    )

    registries.register_code(OPERATOR_INVALID)
    registries.register_check(OperatorRules())
    registries.register_code(EFFECT_RESULT_INVALID)
    registries.register_check(EffectContract())
    subgraph = StaticFragment(
        OWNER,
        "kind:subgraph",
        {
            "required": ["exports"],
            "oneOf": [{"required": ["body"]}, {"required": ["graph_from"]}],
            "properties": {
                "exports": PAIR,
                "body": {"type": "array", "minItems": 1, "items": {"$ref": "#/$defs/stage"}},
                "graph_from": SOURCE,
            },
        },
        references=(FragmentReference("graph_from", "output"),),
        body="body",
    )
    callback_wait = StaticFragment(
        OWNER,
        "kind:wait",
        {
            "required": ["for", "deadline"],
            "properties": {
                "for": variant("callback", {"type": "string", "pattern": "^schema:[^@]+@.+$"}),
                "deadline": {"const": "none"},
            },
        },
        references=(FragmentReference("for/callback", "catalog_item"),),
    )
    effect = StaticFragment(
        OWNER,
        "kind:effect",
        {
            "required": ["effect"],
            "properties": {
                "effect": {"type": "string", "pattern": "^effect:[a-z][a-z0-9_-]*@[0-9][0-9a-z.]*$"}
            },
        },
        references=(FragmentReference("effect", "catalog_item"),),
    )
    for kind, fragment in (
        ("effect", effect),
        ("map", MAP),
        ("operator", OPERATOR),
        ("subgraph", subgraph),
        ("wait", callback_wait),
    ):
        registries.register_kind(KindEntry(kind, OWNER, True))
        registries.register_fragment(fragment)


def projection_names(stage: StageDecl) -> set[str]:
    from mission_control.domain.engine.compiler.loop_contracts import loop_pairs

    nested = {
        "results." + name
        for child in to_stages(stage.kind_fields.get("body"))
        if child.kind == "loop"
        for name, _ in loop_pairs(child.kind_fields, "exports")
    }
    return (
        nested
        | {"results"}
        | {
            "results." + output.name
            for child in to_stages(stage.kind_fields.get("body"))
            for output in child.outputs
        }
    )


def generated(
    stage: PlannedStage, name: str, form: Form, bound: int | None
) -> ResolvedOutputContract:
    return ResolvedOutputContract(
        stage.address,
        name,
        None,
        form,
        None,
        "application/json",
        True,
        bound,
        (),
        {},
        (),
        (),
        {"form": "built_in"},
        standard=True,
    )


def source_collection(state: Compilation, stage: PlannedStage) -> ResolvedOutputContract | None:
    over = stage.decl.kind_fields.get("over")
    if isinstance(over, str):
        key, _, output = over.partition(".")
        producer, visible = state.find_stage(key, stage)
        if visible and producer and producer.outputs:
            return producer.outputs.outputs.get(output)
    return None


def key_bound(state: Compilation, stage: PlannedStage) -> int | None:
    over = stage.decl.kind_fields.get("over")
    keys: object
    if isinstance(over, list):
        keys = [r.get("key") for r in over if isinstance(r, dict)]
    else:
        source = source_collection(state, stage)
        schema = source.schema.document if source and source.schema else {}
        properties = schema.get("properties")
        key = properties.get("key") if isinstance(properties, Mapping) else None
        keys = key.get("enum") if isinstance(key, Mapping) else None
    if not isinstance(keys, list) or not all(isinstance(k, str) for k in keys):
        return None
    return max((len(write_canonical(k)) - 2 for k in keys), default=0)


def map_projections(state: Compilation, stage: PlannedStage) -> dict[str, ResolvedOutputContract]:
    from mission_control.domain.engine.compiler.graph_passes import list_sources

    requested = {
        source.rest
        for consumer in state.stages
        for binding in consumer.decl.inputs
        for source in list_sources(consumer, binding)
        if source.form == "output" and state.find_stage(source.stage, consumer)[0] is stage
    }
    fields = stage.decl.kind_fields
    count = fields.get("max_items")
    key_size = key_bound(state, stage)
    result = {"results": generated(stage, "results", "collection", None)}
    for child in state.stages:
        if child.container != stage.address or not child.outputs:
            continue
        for out in child.outputs.outputs.values():
            if out.standard:
                continue
            name = "results." + out.name
            if name not in requested:
                continue
            bound = None
            if isinstance(count, int) and key_size is not None and out.max_bytes is not None:
                bound = 32 + count * (127 + key_size + out.max_bytes)
            if out.form == "collection":
                result[name] = replace(
                    generated(stage, name, "collection", bound),
                    schema=out.schema,
                    array_valued_rows=out.array_valued_rows,
                )
            else:
                result[name] = generated(stage, name, "structured", bound)
    return result


def item_promise(state: Compilation, holder: PlannedStage) -> ResolvedOutputContract:
    src = source_collection(state, holder)
    if src:
        return replace(src, stage=Address(holder.address), name="item", form="structured")
    over = holder.decl.kind_fields.get("over")
    size = (
        max((len(write_canonical(row)) for row in over), default=0)
        if isinstance(over, list)
        else None
    )
    return generated(holder, "item", "structured", size)
