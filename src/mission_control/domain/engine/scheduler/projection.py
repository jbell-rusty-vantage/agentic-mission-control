"""Apply each decision to a private copy of the loaded scope before the next rule reads it."""

from collections.abc import Mapping
from dataclasses import replace

from mission_control.domain.engine.compiler.compile_types import Address
from mission_control.domain.engine.expressions import FactName, Facts

from .decisions import Admit, Decide, DecidedView, Decision, Route, Skip
from .state import AcceptedHeadView, RunState, UnitView


def compute_system_facts(units: Mapping[Address, UnitView]) -> Facts:
    system = {}
    for unit in units.values():
        key = unit.stage.rsplit("/", 1)[-1]
        values = {
            "status": unit.status,
            "attempt": unit.attempt,
            "iteration": 0,
            "items_total": 0,
            "items_accepted": 0,
            "items_failed": 0,
            "cost_used": 0.0,
        }
        system.update({FactName(f"{key}.{name}"): value for name, value in values.items()})
    return system


class StepProjection:
    def __init__(self, state: RunState) -> None:
        self.units = dict(state.units)
        self.outcomes = dict(state.edge_outcomes)
        self.heads = dict(state.accepted_heads)
        self.declared = dict(state.facts)
        self.decisions: list[Decision] = []
        self.view = DecidedView(self.units, self.outcomes, self.heads)

    def facts(self) -> Facts:
        return {**self.declared, **compute_system_facts(self.units)}

    def append(self, decision: Decision) -> None:
        self.decisions.append(decision)
        match decision:
            case Route():
                for edge in decision.outcomes:
                    self.outcomes[decision.upstream, edge.consumer, edge.form] = edge.outcome
            case Skip():
                u = self.units[decision.address]
                self.units[u.address] = replace(
                    u,
                    status="skipped",
                    held=False,
                    release_result="skip",
                    reason=decision.reason,
                    wait_reason=None,
                    wait_detail=None,
                )
            case Admit():
                u = self.units[decision.address]
                self.units[u.address] = replace(
                    u,
                    status="running",
                    attempt=decision.attempt,
                    pending=True,
                    holds_slot=u.kind in {"agent", "call"},
                    start_listed=False,
                    session_started=False,
                    last_mark_at=None,
                    wait_reason=None,
                    wait_detail=None,
                )
            case Decide():
                self._decide(decision)

    def _decide(self, decision: Decide) -> None:
        u = self.units[decision.address]
        pending = u.pending and not decision.settles
        if decision.cause == "settlement" and u.attempt == decision.attempt:
            pending = False
        self.units[u.address] = replace(
            u,
            status=decision.status,
            held=decision.held,
            wait_reason=decision.wait_reason,
            wait_detail=decision.wait_detail,
            release_result=decision.release_result or u.release_result,
            reason=decision.reason,
            reason_detail=decision.reason_detail,
            pending=pending,
            holds_slot=pending
            and u.kind in {"agent", "call"}
            and decision.status in {"running", "paused", "waiting"},
        )
        for output in decision.accepted:
            self.heads[u.address, output.name] = AcceptedHeadView(
                u.address,
                output.name,
                output.hash,
                output.size,
                output.media_type,
                output.revision_id,
                output.revision,
            )
        self.declared.update(decision.facts)
