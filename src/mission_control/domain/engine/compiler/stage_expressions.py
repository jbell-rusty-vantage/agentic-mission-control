"""Pass 11, `expressions` (03, A7): each expression of the base schema compiled against the fact
types of its place, through the Expression evaluator's `compile` only.

A stage's `when` reads the facts of the stages it may bind, and not its own; a route branch's `when`
reads those and also its own stage's. Facts are the declared facts, the system facts and the facts
the kind's fragment gives. An expression that reads a fact of a stage or an output that is not whole
is skipped with no finding (A1).
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence

from mission_control.domain.engine.compiler.compile_state import Compilation, PlannedStage
from mission_control.domain.engine.compiler.findings import DraftFinding, Remedy
from mission_control.domain.engine.compiler.manifest_parse import SYSTEM_FACTS
from mission_control.domain.engine.compiler.manifest_pointer import join
from mission_control.domain.engine.compiler.manifest_types import JsonPointer
from mission_control.domain.engine.expressions import (
    CelProgram,
    ExpressionError,
    FactName,
    FactType,
    FactTypes,
)

_NAMED = re.compile(r"^`([^`]+)`")
_DOTTED = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*")


def _facts_of(
    state: Compilation, index: int, stage: PlannedStage
) -> tuple[dict[str, FactType], set[str]]:
    """The facts a stage offers, by `<stage key>.<fact>`, and those of them that are not whole."""
    facts: dict[str, FactType] = {}
    broken: set[str] = set()
    key = stage.decl.key
    resolved = stage.outputs.outputs if stage.outputs is not None else {}
    for output in stage.decl.outputs:
        promise = resolved.get(output.name)
        declared = promise.facts if promise is not None else (output.facts or ())
        for fact in declared:
            name = f"{key}.{fact.name}"
            facts[name] = fact.type
            if promise is None or not state.output_whole(stage, output.name):
                broken.add(name)
    for name, kind in SYSTEM_FACTS:
        facts[f"{key}.{name}"] = kind  # type: ignore[assignment]
    fragment = state.registries.fragment(stage.decl.kind)
    if fragment is not None:
        for name, kind in fragment.facts_given(stage.decl, state.world).items():
            facts[f"{key}.{name}"] = kind
    if not stage.whole:
        broken |= set(facts)
    return facts, broken


def compile_expressions(state: Compilation) -> None:
    offered: dict[str, tuple[dict[str, FactType], set[str]]] = {}
    for index, stage in enumerate(state.stages):
        if stage.first:
            offered[stage.decl.key] = _facts_of(state, index, stage)
    for stage in state.stages:
        if not (stage.whole and stage.first):
            continue
        others = [k for k in offered if k != stage.decl.key]
        if stage.decl.when is not None:
            _one(state, stage, stage.decl.when, join(stage.where, "when"), others, offered)
        for r, route in enumerate(stage.decl.routes):
            for b, branch in enumerate(route.branches):
                where = join(stage.where, "routes", r, "branches", b, "when")
                _one(state, stage, branch.when, where, [*others, stage.decl.key], offered)


def _one(
    state: Compilation,
    stage: PlannedStage,
    text: str,
    where: JsonPointer,
    keys: Sequence[str],
    offered: Mapping[str, tuple[dict[str, FactType], set[str]]],
) -> None:
    facts: dict[FactName, FactType] = {}
    broken: set[str] = set()
    for key in keys:
        given, not_whole = offered[key]
        facts.update({FactName(k): v for k, v in given.items()})
        broken |= not_whole
    result = state.evaluator.compile(text, FactTypes(facts))
    if isinstance(result, CelProgram):
        if any(name in broken for name in result.reads):
            return  # it reads what is not whole: skipped, with no finding
        stage.programs[where] = result
        return
    finding = _finding(state, text, where, result, offered)
    if finding is not None:
        state.add(finding, step=11, subject=stage.address)


def _read_name(text: str, error: ExpressionError) -> str:
    named = _NAMED.match(error.message)
    if named:
        return named.group(1)
    match = _DOTTED.match(text, error.offset)
    return match.group(0) if match else text


def _finding(
    state: Compilation,
    text: str,
    where: JsonPointer,
    error: ExpressionError,
    offered: Mapping[str, tuple[dict[str, FactType], set[str]]],
) -> DraftFinding | None:
    field = where.rsplit("/", 1)[-1]
    if error.code == "FACT_UNKNOWN":
        name = _read_name(text, error)
        stage_key, _, rest = name.partition(".")
        producer = state.first_stage(stage_key)
        if (
            producer is not None
            and stage_key in offered
            and offered[stage_key][1]
            and not producer.whole
        ):
            return None  # a fact of a stage that is not whole
        why = (
            "Expressions read facts only: declared facts, system facts and the facts a kind gives. "
            "They never read an output's body."
        )
        output = None
        if producer is not None:
            output = next((o for o in producer.decl.outputs if o.name == rest), None)
        if output is not None:
            if output.facts is not None and not state.output_whole(producer, output.name):  # type: ignore[arg-type]
                return None
            what = f"`{field}` reads `{name}`, an output of `{stage_key}`, which is not a fact."
            declared = [f"`{stage_key}.{f.name}`" for f in output.facts or ()]
            if len(declared) == 1:
                text_out = (
                    f"Read the declared fact {declared[0]}, or declare a fact on the output "
                    f"`{output.name}` and read that."
                )
            elif declared:
                text_out = (
                    f"Read one of the declared facts {', '.join(declared)}, or declare a fact on "
                    f"the output `{output.name}` and read that."
                )
            else:
                text_out = f"Declare a fact on the output `{output.name}` and read that."
        else:
            what = f"`{field}` reads `{name}`, which is not a fact of this place."
            text_out = "Read a declared fact, or declare one on the output."
        return DraftFinding("FACT_UNKNOWN", None, where, what, why, Remedy(text_out))
    if error.code == "EXPRESSION_TOO_COSTLY":
        what = (
            f"`{field}` holds an expression whose {error.reason} is over its bound: "
            f"{error.message}."
        )
        why = "Every expression is bounded at compile."
        text_out = "Split the condition, or declare a fact that carries the computed value."
        return DraftFinding(error.code, error.reason, where, what, why, Remedy(text_out))
    what = f"`{field}` holds `{text}`: {error.message}, at character {error.offset}."
    why = "One language, CEL, with a boolean result and CEL's standard functions only."
    return DraftFinding(
        str(error.code), error.reason, where, what, why, Remedy("Rewrite the condition.")
    )
