"""Pass 11, `expressions` (03, A7): each expression of the base schema compiled against the fact
types of its place, through the Expression evaluator's `compile` only.

A stage's `when` reads the facts of the stages it may bind, and not its own; a route branch's `when`
reads those and also its own stage's. Facts are the declared facts, the system facts and the facts
the kind's fragment gives. An expression that reads a fact of a stage or an output that is not whole
is skipped with no finding (A1).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from mission_control.domain.engine.compiler.compile_state import Compilation, PlannedStage
from mission_control.domain.engine.compiler.findings import DraftFinding, Remedy
from mission_control.domain.engine.compiler.fragment_places import (
    find_matches,
)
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


def _facts_of(state: Compilation, stage: PlannedStage) -> tuple[dict[str, FactType], set[str]]:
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
            unresolved = promise is None and state.world is not None
            if unresolved or not state.output_whole(stage, output.name):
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


Offered = Mapping[str, tuple[dict[str, FactType], set[str]]]


def compile_expressions(state: Compilation) -> None:
    """Every expression of the base schema and of the fragments, each program kept under its
    pointer in its stage's programs or the workflow's."""

    facts_by_stage = {id(stage): _facts_of(state, stage) for stage in state.stages if stage.first}

    def list_offered(
        stages: Sequence[PlannedStage],
    ) -> dict[str, tuple[dict[str, FactType], set[str]]]:
        return {s.decl.key: facts_by_stage[id(s)] for s in stages if id(s) in facts_by_stage}

    def list_scope(stage: PlannedStage | None) -> list[PlannedStage]:
        if stage is None:
            return [s for s in state.stages if s.container == "" and s.first]
        visible = state.visible_containers(stage)
        return [s for s in state.stages if s.first and s.container in visible and s is not stage]

    for stage in state.stages:
        if not (stage.whole and stage.first):
            continue
        scope = list_offered(list_scope(stage))
        if stage.decl.when is not None:
            where = join(stage.where, "when") if stage.expanded_from is None else stage.where
            _one(state, stage, stage.decl.when, where, scope)
        with_own = {**scope, **list_offered([stage])}
        for r, route in enumerate(stage.decl.routes):
            for b, branch in enumerate(route.branches):
                where = join(stage.where, "routes", r, "branches", b, "when")
                _one(state, stage, branch.when, where, with_own)
    for fragment in state.registries.fragments():
        for expression in fragment.expressions:
            for found in find_matches(state, fragment.applies_to, expression.pointer):
                if not isinstance(found.value, str):
                    continue
                holder = found.stage
                if holder is not None and not (holder.whole and holder.first):
                    continue
                if expression.reads == "roots":
                    roots = {"": (dict(expression.roots), set[str]())}
                    _one(state, holder, found.value, found.where, roots)
                elif expression.reads == "body" and holder is not None:
                    inner = [s for s in state.stages if s.first and s.container == holder.address]
                    _one(state, holder, found.value, found.where, list_offered(inner))
                else:
                    _one(state, holder, found.value, found.where, list_offered(list_scope(holder)))


def _one(
    state: Compilation,
    stage: PlannedStage | None,
    text: str,
    where: JsonPointer,
    offered: Offered,
) -> None:
    facts: dict[FactName, FactType] = {}
    broken: set[str] = set()
    for given, not_whole in offered.values():
        facts.update({FactName(k): v for k, v in given.items() if k not in not_whole})
        broken |= not_whole
    result = state.evaluator.compile(text, FactTypes(facts))
    if isinstance(result, CelProgram):
        if stage is None:
            state.workflow_programs[where] = result
        else:
            stage.programs[where] = result
        return
    if result.code == "FACT_UNKNOWN" and _reads_what_is_not_whole(
        state, _read_name(result), broken
    ):
        return  # it reads a fact of a stage or an output that is not whole: no finding
    if state.world is None and result.code == "FACT_UNKNOWN":
        name = _read_name(result)
        state.not_checked.append(
            f"{where}: `{text}` reads `{name}`, which `validate` cannot see: a contract profile "
            "may declare it, and `check` judges it."
        )
        return
    finding = _write_finding(state, text, where, result)
    state.add(finding, step=11, subject=stage.address if stage is not None else "")


def _reads_what_is_not_whole(state: Compilation, name: str, broken: set[str]) -> bool:
    """A name an expression reads that is a fact of a stage or an output that is not whole, or
    that such an output may declare through its contract profile."""
    if name in broken:
        return True
    stage_key = name.partition(".")[0]
    for stage in state.stages:
        if stage.decl.key != stage_key or not stage.first:
            continue
        if not stage.whole or state.list_outputs_not_whole(stage):
            return True
    return False


def _read_name(error: ExpressionError) -> str:
    """The name a FACT_UNKNOWN reads, as the Expression evaluator gives it; a FACT_UNKNOWN with no
    name is the evaluator's defect, and raises."""
    if error.name is None:
        raise RuntimeError(f"the Expression evaluator gave {error.code} with no name: {error}")
    return error.name


def _write_finding(
    state: Compilation,
    text: str,
    where: JsonPointer,
    error: ExpressionError,
) -> DraftFinding:
    field = where.rsplit("/", 1)[-1]
    if error.code == "FACT_UNKNOWN":
        name = _read_name(error)
        stage_key, _, rest = name.partition(".")
        producer = state.find_first_stage(stage_key)
        why = (
            "Expressions read facts only: declared facts, system facts and the facts a kind gives. "
            "They never read an output's body."
        )
        output = None
        if producer is not None:
            output = next((o for o in producer.decl.outputs if o.name == rest), None)
        if output is not None:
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
