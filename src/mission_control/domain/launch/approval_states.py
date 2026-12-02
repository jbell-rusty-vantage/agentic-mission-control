"""Effective approval state and ordered start refusal (04, A5 and A6)."""

from datetime import datetime
from typing import Literal

from mission_control.domain.engine.canonical_json import Hash
from mission_control.domain.launch.launch_types import ApprovalFacts, ApprovalKind, ApprovalState


def is_expired(expires_at: datetime, observed_at: datetime) -> bool:
    return observed_at >= expires_at


def effective_state(
    kind: ApprovalKind, stored: ApprovalState, lapses_at: datetime, now: datetime
) -> ApprovalState:
    timed = ("pending", "approved") if kind == "one_start" else ("pending", "active")
    return "lapsed" if stored in timed and is_expired(lapses_at, now) else stored


def lapse_reason(stored: ApprovalState) -> Literal["unanswered", "unused"]:
    return "unanswered" if stored == "pending" else "unused"


def start_refusal(
    approval: ApprovalFacts | None, run_hash: Hash, now: datetime
) -> tuple[str, str | None] | None:
    if approval is None:
        return "APPROVAL_REQUIRED", "no_approval"
    state = effective_state("one_start", approval.stored_state, approval.lapses_at, now)
    if state == "lapsed":
        return "APPROVAL_LAPSED", lapse_reason(approval.stored_state)
    if state == "revoked":
        return "APPROVAL_REVOKED", "declined" if approval.answer == "no" else "revoked"
    if state == "used":
        return "APPROVAL_USED", None
    if state == "approved":
        return (
            None
            if run_hash == approval.configuration_hash
            else ("CONFIGURATION_MISMATCH", "configuration")
        )
    return "APPROVAL_REQUIRED", "pending"
