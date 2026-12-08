"""Fold the settled members of a single concrete loop iteration at one scheduler position."""

from collections.abc import Mapping
from typing import Any, Literal, cast

from mission_control.domain.engine.canonical_json import hash_canonical
from mission_control.domain.engine.compiler.compile_types import Address, GraphIR, GraphStage
from mission_control.domain.engine.compiler.loop_contracts import loop_pairs
from mission_control.domain.engine.expressions import CelExpressionEvaluator, FactName
from mission_control.domain.engine.scheduler.completion import settled
from mission_control.domain.engine.scheduler.decisions import Decide, Iterate, NewUnit
from mission_control.domain.engine.scheduler.state import FactValue, RunState, UnitView


def _members(
    definition: GraphStage, unit: UnitView, graph: GraphIR, iteration: int
) -> tuple[NewUnit, ...]:
    prefix = f"{unit.address}/iter:{iteration}"
    return tuple(
        NewUnit(
            Address(f"{prefix}/{stage.rsplit('/', 1)[-1]}"),
            stage,
            graph.stages[stage].kind,
            unit.address,
        )
        for stage in definition.children
    )


def _references(
    definition: GraphStage,
    prefix: str,
    state: RunState,
    graph: GraphIR,
    group: Literal["carry", "exports"],
) -> dict[str, dict[str, Any]]:
    selected = {}
    for alias, selector in loop_pairs(definition.kind_fields, group):
        child, _, output = selector.partition(".")
        address = Address(f"{prefix}/{child}")
        head = state.accepted_heads.get((address, output))
        if head is not None and head.revision_id:
            declared = graph.stages[state.units[address].stage].outputs
            form = next(contract.form for contract in declared if contract.name == output)
            selected[alias] = {
                "form": form,
                "address": address,
                "output": output,
                "attempt": state.units[address].attempt,
                "revision_id": head.revision_id,
                "revision": head.revision,
                "hash": head.hash,
                "size": head.size,
                "media_type": head.media_type,
            }
    return selected


def _exhausted(
    unit: UnitView, iteration: int, reason: str, history: list[dict[str, Any]], reject: bool
) -> Decide:
    return Decide(
        unit.address,
        unit.attempt,
        "closed" if reject else "wait",
        "rejected",
        not reject,
        None if reject else "person",
        None if reject else reason,
        "closed" if reject else "wait",
        None,
        None,
        (),
        {},
        None,
        None,
        witness={"reason": reason, "iteration": iteration, "history": history},
    )


def advance_loop(
    definition: GraphStage, unit: UnitView, graph: GraphIR, state: RunState
) -> Iterate | Decide | None:
    """Emit at most one position-fenced decision. Pending children cannot advance a round."""
    previous = cast(Mapping[str, Any], unit.expansion or {})
    if unit.status != "ready" or previous.get("winner") is not None:
        return None
    iteration = int(previous.get("iteration", 0))
    cap = int(previous.get("max_iterations", definition.kind_fields["max_iterations"]))
    history = list(previous.get("history", []))
    # Fences and cap increases come from the run's authorized decision state.
    for fence in ("authority_breach", "hard_budget"):
        if previous.get(fence):
            return _exhausted(unit, iteration, fence, history, False)
    if iteration == 0:
        return Iterate(
            unit.address,
            1,
            _members(definition, unit, graph, 1),
            expansion={
                **previous,
                "iteration": 1,
                "max_iterations": cap,
                "history": [],
                "carry": {},
                "reason": "initial",
            },
        )
    current = _members(definition, unit, graph, iteration)
    children = [state.units.get(member.address) for member in current]
    if any(child is None or not settled(child) or child.pending for child in children):
        return None
    prefix = f"{unit.address}/iter:{iteration}"
    carry = _references(definition, prefix, state, graph, "carry")
    exports = _references(definition, prefix, state, graph, "exports")
    facts: dict[FactName, FactValue] = {}
    feedback = []
    check_passed = True
    for member in current:
        key = member.stage.rsplit("/", 1)[-1]
        child_facts = state.scoped_facts.get(member.address, {})
        for name, value in child_facts.items():
            facts[FactName(f"{key}.{name}")] = value
        child = graph.stages[member.stage]
        if child.kind_fields.get("role") == "judge":
            for contract in child.outputs:
                head = state.accepted_heads.get((member.address, contract.name))
                if head and head.assessment:
                    feedback.append(
                        {
                            "source": member.address,
                            "revision": head.revision_id,
                            "hash": head.hash,
                            "assessment": head.assessment,
                        }
                    )
        if str(child.kind_fields.get("operator", "")).split("@", 1)[0] == "operator:validate":
            if child_facts.get("ok") is False:
                check_passed = False
    score = facts.get(FactName(str(definition.kind_fields.get("score_fact", ""))))
    if type(score) not in (int, float):
        score = None
    progress = facts.get(FactName(str(definition.kind_fields.get("progress_fact", ""))))
    digest = hash_canonical({key: ref["hash"] for key, ref in carry.items()})
    best_score = previous.get("best_score")
    if not isinstance(progress, bool):
        progress = (
            (best_score is None or score > best_score)
            if score is not None
            else digest != previous.get("carry_digest")
        )
    flat = 0 if not history or progress else previous.get("non_improvements", 0) + 1
    successful = all(child and child.status in {"accepted", "skipped"} for child in children)
    eligible = (
        successful
        and check_passed
        and len(exports) == len(loop_pairs(definition.kind_fields, "exports"))
    )
    observation = {
        "iteration": iteration,
        "carry": carry,
        "exports": exports,
        "facts": facts,
        "eligible": eligible,
        "score": score,
        "carry_digest": digest,
        "feedback": feedback,
    }
    history.append(observation)
    best = previous.get("best")
    if eligible and score is not None and (best_score is None or score > best_score):
        best, best_score = iteration, score
    programs = [p for pointer, p in definition.programs.items() if pointer.endswith("/until")]
    if len(programs) != 1:
        raise ValueError(f"Loop {definition.address} must have one compiled until program")
    passed = CelExpressionEvaluator().eval(programs[0], facts) is True
    winner = None
    if passed and eligible:
        reason, winner = "until", iteration
    elif not successful:
        return _exhausted(unit, iteration, "body_failed", history, definition.on_fail == "fail")
    elif flat >= int(cast(int, definition.kind_fields.get("patience", 3))):
        reason = "patience"
    elif previous.get("soft_budget"):
        reason = "soft_budget"
    elif iteration >= cap:
        reason = "max_iterations"
    else:
        reason = "continue"
    if winner is None and reason != "continue":
        policy = definition.kind_fields.get("on_exhausted", "hold")
        if policy != "accept_best" or best is None:
            return _exhausted(unit, iteration, reason, history, policy == "reject")
        winner = best
    next_iteration = iteration if winner is not None else iteration + 1
    expansion = {
        **previous,
        "iteration": next_iteration,
        "max_iterations": cap,
        "reason": reason,
        "best": best,
        "best_score": best_score,
        "non_improvements": flat,
        "carry": carry,
        "carry_digest": digest,
        "history": history,
    }
    if winner is not None:
        expansion.update(winner=winner, exports=history[winner - 1]["exports"])
    units = () if winner is not None else _members(definition, unit, graph, next_iteration)
    return Iterate(unit.address, next_iteration, units, expansion=expansion)
