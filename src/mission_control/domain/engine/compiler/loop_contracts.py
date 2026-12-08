"""Authored loop and human checkpoint fields, and the loop's exported source selectors."""

from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Literal

from mission_control.domain.engine.compiler.base_schema import KEY_PATTERN
from mission_control.domain.engine.compiler.compile_types import (
    FragmentExpression,
    FragmentReference,
    KindEntry,
)
from mission_control.domain.engine.compiler.manifest_parse import to_stages
from mission_control.domain.engine.compiler.manifest_types import StageDecl
from mission_control.domain.engine.compiler.registry.registered_check import StaticFragment

if TYPE_CHECKING:
    from mission_control.domain.engine.compiler.registry.compiler_registries import (
        CompilerRegistries,
    )

PAIR = {
    "type": "array",
    "items": {
        "type": "object",
        "additionalProperties": False,
        "required": ["output", "from"],
        "properties": {
            "output": {"type": "string", "pattern": KEY_PATTERN},
            "from": {"type": "string", "pattern": r"^[a-z][a-z0-9_]*\.[a-z0-9][a-z0-9_-]*$"},
        },
    },
}
POSITIVE = {"type": "integer", "minimum": 1}
FACT = {"type": "string", "pattern": r"^[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$"}
REVIEWERS = {
    "type": "array",
    "minItems": 1,
    "uniqueItems": True,
    "items": {"type": "string", "minLength": 1},
}
LOOP = StaticFragment(
    "12-kinds-of-stage",
    "kind:loop",
    {
        "required": ["body", "until", "max_iterations"],
        "properties": {
            "body": {"type": "array", "minItems": 1, "items": {"$ref": "#/$defs/stage"}},
            "until": {"type": "string", "minLength": 1},
            "max_iterations": POSITIVE,
            "patience": POSITIVE,
            "progress_fact": FACT,
            "score_fact": FACT,
            "session": {"enum": ["continue", "fresh"]},
            "on_exhausted": {"enum": ["hold", "reject", "accept_best"]},
            "carry": PAIR,
            "exports": PAIR,
        },
        "if": {
            "required": ["on_exhausted"],
            "properties": {"on_exhausted": {"const": "accept_best"}},
        },
        "then": {"required": ["score_fact"]},
    },
    expressions=(FragmentExpression("until", "body"),),
    body="body",
)
CHECKPOINT = StaticFragment(
    "14-human-review-and-holds",
    "kind:checkpoint",
    {
        "required": ["packet"],
        "properties": {
            "packet": {"type": "array", "minItems": 1, "items": {"type": "string", "minLength": 1}},
            "reviewers": REVIEWERS,
            "second_person": {"type": "boolean"},
            "rejudge_edit": {"type": "boolean"},
        },
    },
    references=(FragmentReference("packet/*", "output"),),
)
REVIEW_WORKFLOW = StaticFragment(
    "14-human-review-and-holds",
    "workflow",
    {"properties": {"reviewers": REVIEWERS, "second_person": {"type": "boolean"}}},
)


def register_loops(registries: "CompilerRegistries") -> None:
    from mission_control.domain.engine.compiler.judge_rules import JUDGE_INVALID, JudgeRules

    registries.register_code(JUDGE_INVALID)
    registries.register_check(JudgeRules())
    registries.register_kind(KindEntry("loop", LOOP.owner, True))
    registries.register_kind(KindEntry("checkpoint", CHECKPOINT.owner, True))
    for fragment in (LOOP, CHECKPOINT, REVIEW_WORKFLOW):
        registries.register_fragment(fragment)


def loop_pairs(
    fields: Mapping[str, object], group: Literal["exports", "carry"]
) -> Sequence[tuple[str, str]]:
    """Read explicit pairs in authored order, or the immediate body's output defaults."""
    rows = fields.get(group)
    if isinstance(rows, list):
        return [
            (row["output"], row["from"])
            for row in rows
            if isinstance(row, dict)
            and isinstance(row.get("output"), str)
            and isinstance(row.get("from"), str)
        ]
    return [
        (output.name, f"{child.key}.{output.name}")
        for child in to_stages(fields.get("body"))
        for output in child.outputs
    ]


def loop_offered(stage: StageDecl) -> set[str]:
    names = {name for name, _ in loop_pairs(stage.kind_fields, "exports")}
    return names | {"history." + name for name in names}
