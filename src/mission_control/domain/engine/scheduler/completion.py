"""The run's end and its acceptance (05 A9)."""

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
