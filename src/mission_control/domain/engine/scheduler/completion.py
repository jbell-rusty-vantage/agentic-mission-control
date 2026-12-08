"""The run's end and its acceptance (05 A9)."""

from collections.abc import Sequence
from dataclasses import replace

from mission_control.domain.engine.compiler.compile_types import GraphExport

from .decisions import Complete, DecidedView
from .state import UnitView


def settled(unit: UnitView) -> bool:
    return unit.status in {"accepted", "skipped", "cancelled", "invalidated"} or (
        unit.status in {"rejected", "failed"} and not unit.held
    )


def is_run_closed(view: DecidedView) -> bool:
    return all(settled(unit) and not unit.pending for unit in view.units.values())


def judge_run_accepted(view: DecidedView) -> bool:
    return all(
        unit.status not in {"rejected", "failed"}
        and not (unit.status == "cancelled" and unit.reason == "upstream_not_accepted")
        for unit in view.units.values()
    )


def decide_outcome(view: DecidedView, fail_fast_hit: bool) -> Complete:
    if fail_fast_hit:
        return Complete("failed", False, "fail_fast")
    return Complete("completed", judge_run_accepted(view), "closed")


def close_exports(outcome: Complete, exports: Sequence[GraphExport], view: DecidedView) -> Complete:
    accepted = outcome.accepted
    reviewed: dict[str, object] = {}
    for export in exports:
        head = view.accepted_heads.get((export.source, export.output))
        if not export.after:
            if export.required and head is None:
                accepted = False
            continue
        acts = []
        for address in export.after:
            guard = view.units.get(address)
            decision = (guard.expansion or {}).get("signed_review") if guard else None
            revisions = decision.get("revisions") if isinstance(decision, dict) else None
            if (
                guard
                and guard.status == "accepted"
                and isinstance(decision, dict)
                and head
                and head.revision_id
                and isinstance(revisions, list)
                and head.revision_id in revisions
            ):
                acts.append(
                    {
                        "checkpoint": address,
                        "act": decision["act"],
                        "packet_hash": decision["packet_hash"],
                        "round": decision["round"],
                    }
                )
        if head and len(acts) == len(export.after):
            reviewed[export.name] = {
                "source": export.source,
                "output": export.output,
                "revision_id": head.revision_id,
                "hash": head.hash,
                "guards": acts,
            }
        elif export.required:
            accepted = False
    return replace(outcome, accepted=accepted, reviewed_exports=reviewed or None)
