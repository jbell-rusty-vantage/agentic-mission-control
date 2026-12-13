"""Execute graph definitions as isolated instances and fold handled outcomes at their parent."""

from collections import defaultdict
from dataclasses import replace
from datetime import datetime, timedelta

from mission_control.domain.engine.compiler.compile_types import Address, GraphIR
from mission_control.domain.engine.engine_errors import NotBuilt
from mission_control.domain.engine.expressions import ExpressionEvaluator, FactName, Facts
from mission_control.domain.engine.scheduler.completion import (
    close_exports,
    decide_outcome,
    is_run_closed,
    settled,
)
from mission_control.domain.engine.scheduler.decisions import (
    Complete,
    Decide,
    DecidedView,
    Expand,
    Step,
)
from mission_control.domain.engine.scheduler.instances import graph_for_instances, instance_state
from mission_control.domain.engine.scheduler.loop_controller import advance_loop
from mission_control.domain.engine.scheduler.map_controller import map_threshold, member_rows
from mission_control.domain.engine.scheduler.projection import StepProjection, compute_system_facts
from mission_control.domain.engine.scheduler.review_round import open_round
from mission_control.domain.engine.scheduler.slots import grant_slots, measure_argument
from mission_control.domain.engine.scheduler.stagger import stagger_gate
from mission_control.domain.engine.scheduler.state import RunState, TickInputs
from mission_control.domain.engine.scheduler.versions.v1 import (
    MAX_ARGUMENT_BYTES,
    _activate,
    _cancel,
    _change,
    _fold,
    _wake,
)

name = "scheduler@3"


def step(graph: GraphIR, state: RunState, inp: TickInputs, evaluator: ExpressionEvaluator) -> Step:
    return instance_step(graph, state, inp, evaluator, fenced_cancellations=False)


def instance_step(
    graph: GraphIR,
    state: RunState,
    inp: TickInputs,
    evaluator: ExpressionEvaluator,
    *,
    fenced_cancellations: bool,
) -> Step:
    ir = graph_for_instances(graph, state.units)
    if state.allocated_slots is not None:
        cap = min(ir.ceilings.get("max_sessions", state.allocated_slots), state.allocated_slots)
        ir = replace(ir, ceilings={**ir.ceilings, "max_sessions": cap})
    current = instance_state(state)
    projection = StepProjection(current)
    hit = _fold(ir, current, inp, projection)
    siblings: dict[str, list[Address]] = defaultdict(list)
    for address in projection.units:
        siblings[address.rpartition("/")[0]].append(address)

    def facts_for(address: Address) -> Facts:
        scope = address.rpartition("/")[0]
        peers = {a: projection.units[a] for a in siblings[scope]}
        facts = dict(compute_system_facts(peers))
        for a in peers:
            if a in state.scoped_facts:
                facts.update(
                    {
                        FactName(f"{a.rsplit('/', 1)[-1]}.{k}"): v
                        for k, v in state.scoped_facts[a].items()
                    }
                )
        for decision in projection.decisions:
            if isinstance(decision, Decide) and decision.address in peers:
                facts.update(decision.facts)
        return facts

    more = bool(state.settlements)
    deadlines: list[datetime] = []
    owned = frozenset(a for a, u in projection.units.items() if u.scope == state.prefix)
    paused = [
        str(command["prefix"]) for command in state.commands if command.get("kind") == "pause"
    ]
    stop_prefixes = [
        str(command.get("prefix", ""))
        for command in state.commands
        if command.get("kind") == "stop"
    ]
    for address in sorted(owned):
        if any(
            prefix and (address == prefix or address.startswith(prefix + "/"))
            for prefix in stop_prefixes
        ):
            if not settled(unit := projection.units[address]):
                projection.append(_cancel(unit, "stop"))
    stopping = "" in stop_prefixes
    if stopping:
        for address in sorted(owned):
            if not settled(unit := projection.units[address]):
                projection.append(_cancel(unit, "stop"))
        if not state.prefix and is_run_closed(projection.view):
            projection.append(Complete("stopped", False, "stop"))
            return Step(tuple(projection.decisions), None, "stopped", False, projection.view)
        return Step(
            tuple(projection.decisions), _wake(projection, inp), None, False, projection.view
        )
    if not hit:
        _activate(
            ir, projection, evaluator, True, inp.available_inputs, facts_for=facts_for, owned=owned
        )
        ready = []
        for address, unit in tuple(projection.units.items()):
            if address not in owned:
                continue
            if unit.kind == "wait" and unit.status == "running" and unit.pending:
                target = ir.stages[address].kind_fields["for"]
                if isinstance(target, dict):
                    projection.append(
                        replace(
                            _change(unit, "wait", "waiting"),
                            wait_reason="upstream",
                            wait_detail="callback:" + str(target["callback"]),
                        )
                    )
                continue
            if unit.kind == "effect" and unit.wait_reason == "not_chosen_line":
                if (unit.expansion or {}).get("line_selected") is True:
                    projection.append(
                        replace(_change(unit, "release", "ready"), release_result="release")
                    )
                    more = True
                continue
            if (
                unit.status != "ready"
                or unit.pending
                or any(
                    not prefix or address == prefix or address.startswith(prefix + "/")
                    for prefix in paused
                )
            ):
                continue
            if unit.kind == "effect" and (unit.expansion or {}).get("line_selected") is False:
                projection.append(
                    replace(
                        _change(unit, "wait", "waiting"),
                        wait_reason="not_chosen_line",
                        wait_detail="fork selection",
                        release_result="wait",
                    )
                )
                continue
            gate = stagger_gate(unit, projection.units, inp.now)
            if gate is not None:
                retry, witness = gate
                if retry:
                    deadlines.append(retry)
                    if unit.wait_reason != "stagger":
                        projection.append(
                            replace(
                                _change(unit, "wait", "ready"),
                                wait_reason="stagger",
                                wait_detail=str(witness["container"]),
                                witness={"cause": "stagger_wait", **witness},
                            )
                        )
                    continue
                if unit.wait_reason == "stagger":
                    projection.append(
                        replace(
                            _change(unit, "release", "ready"),
                            release_result="release",
                            witness={"cause": "stagger_release", **witness},
                        )
                    )
            if unit.kind == "checkpoint":
                review = open_round(ir.stages[address], unit, state)
                if review:
                    projection.append(review)
                continue
            if unit.kind == "loop":
                definition = graph.stages[state.units[address].stage]
                persisted = replace(state.units[address], status=unit.status)
                move = advance_loop(definition, persisted, graph, state)
                if move is not None:
                    projection.append(move)
                    more = True
                    continue
                if not (unit.expansion or {}).get("winner"):
                    continue
            elif unit.kind in {"map", "subgraph"}:
                if unit.expansion is None:
                    opening = inp.expansions.get(address)
                    if isinstance(opening, Expand):
                        metadata = {**opening.expansion, "opened_at": inp.now.isoformat()}
                        policy = ir.stages[address].kind_fields.get("complete_when")
                        if isinstance(policy, dict) and "deadline" in policy:
                            duration = str(policy["deadline"])
                            suffix = "ms" if duration.endswith("ms") else duration[-1]
                            units = {"ms": 0.001, "s": 1, "m": 60, "h": 3600, "d": 86400}
                            seconds = int(duration.removesuffix(suffix)) * units[suffix]
                            metadata["deadline_at"] = (
                                inp.now + timedelta(seconds=seconds)
                            ).isoformat()
                        opening = replace(opening, expansion=metadata)
                    if isinstance(opening, (Expand, Decide)):
                        projection.append(opening)
                    more = True
                    continue
                rows = member_rows(
                    unit,
                    projection.view,
                    include_outputs=False,
                    fenced_cancellations=fenced_cancellations,
                )
                closes, acceptable = map_threshold(ir.stages[address], rows)
                until = unit.expansion.get("deadline_at")
                deadline = datetime.fromisoformat(until) if isinstance(until, str) else None
                expired = deadline is not None and inp.now >= deadline
                if deadline and not expired:
                    deadlines.append(deadline)
                closes |= expired
                if closes and any(row["status"] == "open" for row in rows):
                    for child in tuple(projection.units.values()):
                        if child.parent == address and child.status in {
                            "ready",
                            "blocked",
                            "running",
                        }:
                            if expired or (
                                not child.pending
                                or ir.stages[address].kind_fields.get("surplus", "cancel")
                                == "cancel"
                            ):
                                projection.append(
                                    _cancel(child, "deadline" if expired else "surplus")
                                )
                                more = True
                    continue
                if not closes:
                    continue
                if not acceptable:
                    projection.append(
                        replace(
                            _change(unit, "closed", "rejected"),
                            witness={
                                "cause": "map_completion",
                                "members": member_rows(
                                    unit, projection.view, fenced_cancellations=fenced_cancellations
                                ),
                            },
                        )
                    )
                    more = True
                    continue
            elif unit.kind not in {"agent", "operator", "call", "wait", "effect"} and not (
                unit.kind == "knowledge" and inp.sealed.scheduler == "scheduler@4"
            ):
                raise NotBuilt(f"kind:{unit.kind}")
            ready.append(unit)
        ready = [u for u in ready if projection.units[u.address].status == "ready"]
        size = measure_argument(projection.decisions, _wake(projection, inp), True, inp.sealed)
        grants, deferred = grant_slots(
            ready,
            projection.view,
            ir,
            inp,
            size,
            max_argument_bytes=MAX_ARGUMENT_BYTES,
            has_decisions=bool(projection.decisions),
            dynamic=True,
            owner_scope=state.prefix,
        )
        more |= deferred
        for grant in grants:
            projection.append(grant)
            if projection.units[grant.address].kind == "wait" and grant.kind == "admit":
                more = True
    end = None
    if not state.prefix and (hit or is_run_closed(projection.view)):
        roots = {a: u for a, u in projection.units.items() if not u.parent}
        complete = decide_outcome(DecidedView(roots, projection.outcomes, projection.heads), hit)
        complete = close_exports(complete, ir.exports, projection.view)
        end = complete.result
        projection.append(complete)
        more = False
    wake = _wake(projection, inp)
    if wake:
        deadlines.append(wake)
    return Step(
        tuple(projection.decisions), min(deadlines, default=None), end, more, projection.view
    )
