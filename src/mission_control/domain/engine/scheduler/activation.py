"""Classify incoming edges, apply the route gate and join, and bind accepted outputs (05 A3)."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Literal

from mission_control.domain.engine.compiler.compile_types import (
    Address,
    GraphBinding,
    GraphIR,
    GraphStage,
)
from mission_control.domain.engine.compiler.manifest_types import Group, JoinRule, Quorum
from mission_control.domain.engine.engine_errors import NotBuilt
from mission_control.domain.engine.expressions import CelProgram, ExpressionEvaluator, Facts
from mission_control.domain.engine.scheduler.decisions import EdgeDecision, Route
from mission_control.domain.engine.scheduler.quorum import threshold_state
from mission_control.domain.engine.scheduler.state import (
    AcceptedHeadView,
    EdgeClass,
    EdgeOutcome,
    ReleaseResult,
    RouteForm,
    SkipReason,
    UnitStatus,
    UnitView,
)

type Bound = Mapping[str, tuple[Address | None, ...]]


@dataclass(frozen=True)
class Incoming:
    upstream: Address
    klass: EdgeClass
    required: bool
    route_forms: tuple[RouteForm, ...]
    outcomes: tuple[EdgeOutcome | None, ...]
    # The transfer plan records the actual status even when several statuses have the same class.
    status: UnitStatus | None = field(default=None, compare=False, repr=False)


@dataclass(frozen=True)
class Activated:
    result: ReleaseResult
    reason: SkipReason | Literal["upstream_not_accepted"] | None = None
    detail: Address | None = None
    surplus: tuple[Address, ...] = ()


_RELEASE = Activated("release")
_INPUT_SKIPPED = Activated("skip", "input_skipped")


def _closed(address: Address) -> Activated:
    return Activated("closed", "upstream_not_accepted", address)


def _route_target(stage: GraphStage, policy: str | Mapping[str, str] | None) -> Address | None:
    if not isinstance(policy, Mapping) or "route" not in policy:
        return None
    prefix, separator, _ = stage.address.rpartition("/")
    return Address(prefix + separator + policy["route"])


def _forms(stage: GraphStage, target: Address) -> tuple[RouteForm, ...]:
    forms: list[RouteForm] = []
    if any(
        target in route.otherwise or any(target in targets for _, targets in route.branches)
        for route in stage.routes
    ):
        forms.append("route")
    if _route_target(stage, stage.on_reject) == target:
        forms.append("on_reject")
    if _route_target(stage, stage.on_fail) == target:
        forms.append("on_fail")
    return tuple(forms)


def _class(
    unit: UnitView,
    only_routes: bool,
    forms: tuple[RouteForm, ...],
    outcomes: tuple[EdgeOutcome | None, ...],
) -> EdgeClass:
    if only_routes and outcomes and all(outcome == "not_taken" for outcome in outcomes):
        return "skipped"
    if unit.status in ("accepted", "skipped"):
        return unit.status
    if unit.status in ("rejected", "failed") and not unit.held:
        return (
            "routed"
            if ("on_reject" if unit.status == "rejected" else "on_fail") in forms
            else "closed"
        )
    return "closed" if unit.status == "cancelled" else "open"


def binding_source(source: str, stage: Address) -> tuple[Address | None, str]:
    """Resolve a written stage key within the consumer's scope; a workflow input has no unit."""
    if source.startswith("/"):
        key, _, output = source[1:].partition(".")
        return Address(key), output
    key, _, output = source.rpartition(".")
    if key == "inputs":
        return None, output
    prefix, separator, _ = stage.rpartition("/")
    return Address(prefix + separator + key), output


def classify(
    consumer: GraphStage,
    ir: GraphIR,
    units: Mapping[Address, UnitView],
    outcomes: Mapping[tuple[Address, Address, RouteForm], EdgeOutcome],
) -> tuple[Incoming, ...]:
    kinds: dict[Address, set[str]] = defaultdict(set)
    for edge in consumer.incoming:
        kinds[edge.source].add(edge.kind)
    required = {
        binding_source(source, consumer.address)[0]
        for binding in consumer.bindings
        if binding.required and binding.form in ("from", "collect")
        for source in binding.sources
    }
    result = []
    for address, edges in sorted(kinds.items()):
        unit = units[address]
        forms = _forms(ir.stages[unit.stage], consumer.address)
        decided = tuple(outcomes.get((address, consumer.address, form)) for form in forms)
        klass = _class(unit, edges == {"route"}, forms, decided)
        result.append(
            Incoming(
                address, klass, "after" in edges or address in required, forms, decided, unit.status
            )
        )
    return tuple(result)


def _gate(incoming: Sequence[Incoming]) -> Activated:
    routed = [x for x in incoming if x.route_forms]
    if not routed or any("taken" in x.outcomes for x in routed):
        return _RELEASE
    for x in routed:
        if x.klass == "open":
            return Activated("wait", detail=x.upstream)
    for x in routed:
        if x.klass == "closed" and all(outcome is None for outcome in x.outcomes):
            return _closed(x.upstream)
    if any("not_taken" in x.outcomes for x in routed):
        return Activated("skip", "route_not_taken")
    return _INPUT_SKIPPED


def _join(rule: JoinRule, incoming: Sequence[Incoming]) -> Activated:
    if not incoming:
        return _RELEASE
    accepted = sum(x.klass in ("accepted", "routed") for x in incoming)
    open_units = tuple(x.upstream for x in incoming if x.klass == "open")
    closed = tuple(
        x.upstream for x in incoming if x.klass == "closed" and (rule != "all" or x.required)
    )
    if isinstance(rule, Quorum):
        threshold = threshold_state(rule.k, accepted, len(open_units))
        if threshold == "satisfied":
            return Activated("release", surplus=open_units if rule.cancel_rest else ())
        if threshold == "impossible":
            return _closed(closed[0]) if closed else _INPUT_SKIPPED
    elif rule == "all":
        if closed:
            return _closed(closed[0])
        if not open_units:
            return _RELEASE if accepted else _INPUT_SKIPPED
    elif rule == "all_settled":
        if not open_units:
            return _RELEASE if accepted or closed else _INPUT_SKIPPED
    elif accepted:
        return Activated("release", surplus=open_units if rule == "first" else ())
    elif not open_units:
        return _closed(closed[0]) if closed else _INPUT_SKIPPED
    return Activated("wait", detail=open_units[0])


def _bind_one(
    binding: GraphBinding,
    classes: Mapping[Address, EdgeClass],
    heads: Mapping[tuple[Address, str], AcceptedHeadView],
    scope: Address,
    available_inputs: frozenset[str] | None,
) -> tuple[Activated, tuple[Address | None, ...]]:
    sources = [binding_source(source, scope) for source in binding.sources]
    open_units = []
    closed = []
    skipped = 0
    for unit, output in sources:
        if (
            unit is None
            and available_inputs is not None
            and output not in available_inputs
            and not output.startswith("@ks:")
        ):
            skipped += 1
            continue
        if unit is None or (classes[unit] == "accepted" and (unit, output) in heads):
            if binding.form != "collect":
                return _RELEASE, (unit,)
        elif classes[unit] == "open":
            open_units.append(unit)
        elif classes[unit] == "closed":
            closed.append(unit)
        elif classes[unit] == "skipped":
            skipped += 1
        elif classes[unit] == "routed" and binding.form == "from":
            return _RELEASE, ()
    if open_units and (binding.required or binding.form != "from"):
        return Activated("wait", detail=open_units[0]), ()
    if binding.form == "collect" and skipped != len(sources):
        return _RELEASE, tuple(unit for unit, _ in sources)
    if not binding.required:
        return _RELEASE, ()
    return (_closed(closed[0]) if closed else _INPUT_SKIPPED), ()


def bind(
    bindings: Sequence[GraphBinding],
    incoming: Sequence[Incoming],
    heads: Mapping[tuple[Address, str], AcceptedHeadView],
    available_inputs: frozenset[str] | None = None,
) -> tuple[Activated, Bound]:
    classes = {x.upstream: x.klass for x in incoming}
    scope = incoming[0].upstream if incoming else Address("")
    bound: dict[str, tuple[Address | None, ...]] = {}
    result = _RELEASE
    priority = {"release": 0, "wait": 1, "skip": 2, "closed": 3}
    for binding in bindings:
        outcome, sources = _bind_one(binding, classes, heads, scope, available_inputs)
        if sources:
            bound[binding.name] = sources
        if priority[outcome.result] > priority[result.result]:
            result = outcome
    return result, bound if result.result == "release" else {}


def evaluate(
    rule: JoinRule,
    incoming: Sequence[Incoming],
    facts: Facts,
    when: CelProgram | None,
    bindings: Sequence[GraphBinding],
    heads: Mapping[tuple[Address, str], AcceptedHeadView],
    evaluator: ExpressionEvaluator,
    *,
    coverage: Mapping[Address, Sequence[str]] | None = None,
    available_inputs: frozenset[str] | None = None,
) -> Activated:
    if isinstance(rule, Group) and coverage is None:
        raise NotBuilt("join:group")
    ordered = sorted(incoming, key=lambda x: x.upstream)
    gate = _gate(ordered)
    if gate.result != "release":
        return gate
    join = (
        _group_join(rule, ordered, coverage or {})
        if isinstance(rule, Group)
        else _join(rule, ordered)
    )
    if join.result != "release":
        return join
    condition = True if when is None else evaluator.eval(when, facts)
    bound, _ = bind(bindings, incoming, heads, available_inputs)
    if bound.result == "closed":
        return bound
    if condition is not True:
        return Activated("skip", "when_unknown" if condition is None else "when_false")
    return join if bound.result == "release" else bound


def _group_join(
    rule: Group, incoming: Sequence[Incoming], coverage: Mapping[Address, Sequence[str]]
) -> Activated:
    members = [edge for edge in incoming if edge.upstream.rsplit("/", 1)[-1] in rule.members]
    accepted = [edge for edge in members if edge.klass in {"accepted", "routed"}]
    possible = [edge for edge in members if edge.klass in {"accepted", "routed", "open"}]

    def satisfies(edges: Sequence[Incoming]) -> bool:
        served = {subject for edge in edges for subject in coverage[edge.upstream]}
        return len(edges) >= rule.threshold and set(rule.subjects) <= served

    if satisfies(accepted):
        return _RELEASE
    if satisfies(possible):
        return Activated(
            "wait", detail=next(edge.upstream for edge in possible if edge.klass == "open")
        )
    if members and all(edge.klass == "skipped" for edge in members):
        return _INPUT_SKIPPED
    return _closed(next(edge.upstream for edge in members if edge not in possible))


def decide_routes(
    upstream: GraphStage, unit: UnitView, facts: Facts, evaluator: ExpressionEvaluator
) -> Route | None:
    reject = _route_target(upstream, upstream.on_reject)
    fail = _route_target(upstream, upstream.on_fail)
    outcomes: dict[tuple[Address, RouteForm], EdgeOutcome] = {}
    if unit.status == "accepted":
        for route in upstream.routes:
            selected: set[Address] = set()
            matched = False
            for program, targets in route.branches:
                if evaluator.eval(program, facts) is True:
                    selected.update(targets)
                    matched = True
                    if route.mode == "exclusive":
                        break
            if not matched:
                selected.update(route.otherwise)
            all_targets = set(route.otherwise).union(*(group for _, group in route.branches))
            for target in all_targets:
                key: tuple[Address, RouteForm] = (target, "route")
                if target in selected:
                    outcomes[key] = "taken"
                else:
                    outcomes.setdefault(key, "not_taken")
    elif unit.held or not (
        (unit.status == "rejected" and reject) or (unit.status == "failed" and fail)
    ):
        return None
    if reject is not None:
        outcomes[reject, "on_reject"] = "taken" if unit.status == "rejected" else "not_taken"
    if fail is not None:
        outcomes[fail, "on_fail"] = "taken" if unit.status == "failed" else "not_taken"
    if not outcomes:
        return None
    return Route(
        unit.address,
        tuple(
            EdgeDecision(target, form, outcome)
            for (target, form), outcome in sorted(outcomes.items())
        ),
    )
