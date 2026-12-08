"""Gate peers of an opted-in map on its first member's recorded provider call."""

from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any, cast

from mission_control.domain.engine.compiler.compile_types import Address
from mission_control.domain.engine.scheduler.completion import settled
from mission_control.domain.engine.scheduler.state import UnitView


def stagger_gate(
    unit: UnitView, units: Mapping[Address, UnitView], now: datetime
) -> tuple[datetime | None, dict[str, object]] | None:
    if unit.kind != "agent":
        return None
    parent = units.get(unit.parent)
    while parent:
        expansion = cast(Mapping[str, Any], parent.expansion or {})
        if parent.kind == "map" and expansion.get("stagger"):
            first = expansion["members"][0]
            if unit.address.startswith(first["prefix"] + "/"):
                return None
            pilots = [units[address] for address in first["units"]]
            admitted = min((p.admitted_at for p in pilots if p.admitted_at), default=None)
            called = min(
                (p.first_model_call_at for p in pilots if p.first_model_call_at), default=None
            )
            witness: dict[str, object] = {"container": parent.address, "pilot": first["prefix"]}
            check = now + timedelta(milliseconds=500)
            if admitted is None:
                if not all(settled(p) and not p.pending for p in pilots):
                    return check, witness
                # A skipped pilot has no admission timestamp. Its peers must still open.
                origin = datetime.fromisoformat(expansion["opened_at"])
                witness["opened_at"] = origin.isoformat()
            else:
                origin = admitted
                witness["admitted_at"] = admitted.isoformat()
            cutoff = origin + timedelta(seconds=5)
            witness["cutoff"] = cutoff.isoformat()
            if called is not None and called <= cutoff:
                witness.update(trigger="first_model_call", first_model_call_at=called.isoformat())
                return None, witness
            if now >= cutoff:
                witness["trigger"] = "timeout"
                return None, witness
            return min(check, cutoff), witness
        parent = units.get(parent.parent)
    return None
