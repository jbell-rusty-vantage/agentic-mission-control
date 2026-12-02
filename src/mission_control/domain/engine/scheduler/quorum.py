"""Thresholds shared by compile-time reachability and the runtime's joins."""

from typing import Literal


def threshold_state(
    required: int, satisfied: int, pending: int
) -> Literal["satisfied", "pending", "impossible"]:
    if satisfied >= required:
        return "satisfied"
    if satisfied + pending < required:
        return "impossible"
    return "pending"
