"""Admission order, capacity accounting and the decision row's byte bound (05 A2.4)."""

from collections.abc import Sequence
from datetime import datetime

from mission_control.domain.engine.canonical_json import encode_value, write_canonical
from mission_control.domain.engine.compiler.compile_types import GraphIR

from .decisions import Admit, Decide, DecidedView, Decision
from .state import SealedValues, TickInputs, UnitView, WaitReason

MAX_ARGUMENT_BYTES = 262_144


def decision_argument(
    decisions: Sequence[Decision], next_wake: datetime | None, more: bool, sealed: SealedValues
) -> dict[str, object]:
    return {
        "scheduler": sealed.scheduler,
        "decisions": encode_value(decisions),
        "next_wake": encode_value(next_wake),
        "more": more,
        "silence_bound_s": sealed.silence_bound_s,
    }


def measure_argument(
    decisions: Sequence[Decision], next_wake: datetime | None, more: bool, sealed: SealedValues
) -> int:
    return len(write_canonical(decision_argument(decisions, next_wake, more, sealed)))


def grant_slots(
    ready: Sequence[UnitView],
    view: DecidedView,
    ir: GraphIR,
    inp: TickInputs,
    size: int,
    *,
    has_decisions: bool = True,
) -> tuple[tuple[Admit | Decide, ...], bool]:
    if size > MAX_ARGUMENT_BYTES:
        return (), True
    capacity_waits = sum(u.wait_reason == "worker_capacity" for u in view.units.values())
    # The UTC rendering has a fixed width, including its two JSON quotes.
    wake_bytes = len(write_canonical(encode_value(inp.now))) - len(b"null")
    slots = sum(u.holds_slot for u in view.units.values())
    pending = sum(u.pending for u in view.units.values())
    free = inp.free_slots.get("agent", 0) - sum(
        u.kind == "agent" and u.status == "running" and u.pending and not u.session_started
        for u in view.units.values()
    )
    cap = ir.ceilings.get("max_sessions")
    order = {stage: index for index, stage in enumerate(ir.order)}
    ordered = sorted(ready, key=lambda u: u.address)
    if cap is not None and slots + len(ready) > cap:
        ordered.sort(key=lambda u: order[u.stage])
    decisions: list[Admit | Decide] = []
    admitted = 0
    for unit in ordered:
        reason: WaitReason | None = None
        if pending >= inp.sealed.scope_width:
            reason, detail = "pending_guard", str(inp.sealed.scope_width)
        elif cap is not None and slots >= cap:
            reason, detail = "declared_cap", "max_sessions"
        elif free <= 0:
            reason, detail = "worker_capacity", "agent"
        decision: Admit | Decide
        if reason is not None:
            if (reason, detail) == (unit.wait_reason, unit.wait_detail):
                continue
            decision = Decide(
                unit.address,
                unit.attempt,
                "wait",
                "ready",
                False,
                reason,
                detail,
                None,
                None,
                None,
                (),
                {},
                None,
                None,
            )
        else:
            if admitted == inp.sealed.admission_batch:
                return tuple(decisions), True
            decision = Admit(
                unit.address, unit.attempt + 1, ir.stages[unit.stage].attempts, "agent"
            )
        extra = len(write_canonical(encode_value(decision))) + int(has_decisions or bool(decisions))
        next_waits = (
            capacity_waits
            - int(unit.wait_reason == "worker_capacity")
            + int(reason == "worker_capacity")
        )
        extra += wake_bytes * (int(bool(next_waits)) - int(bool(capacity_waits)))
        if size + extra > MAX_ARGUMENT_BYTES:
            return tuple(decisions), True
        decisions.append(decision)
        size += extra
        capacity_waits = next_waits
        if isinstance(decision, Admit):
            admitted += 1
            slots += 1
            pending += 1
            free -= 1
    if size == MAX_ARGUMENT_BYTES:
        # This is the final batch. Serializing false costs one more byte than true.
        # Defer its last decision, or just tick again if the observations filled it.
        return tuple(decisions[:-1]), True
    return tuple(decisions), False
