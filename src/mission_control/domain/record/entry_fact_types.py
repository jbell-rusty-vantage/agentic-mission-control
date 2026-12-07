"""JSON types and the narrower per-fact shapes of 07 A5."""

from __future__ import annotations

import math
import re
from typing import get_args

from mission_control.domain.agents.lifecycle_events import LIFECYCLE_EVENTS, HookOutcome
from mission_control.domain.record.entry_types import FactType
from mission_control.domain.surface.edge_types import JsonValue

_STRINGS = {
    ("hook_ran", "event"): set(LIFECYCLE_EVENTS),
    ("hook_ran", "outcome"): set(get_args(HookOutcome)),
    ("message", "role"): {"person", "agent", "system"},
    ("tool_call", "status"): {"ok", "error"},
    ("point", "kind"): {"turn_end", "tool_end", "subagent_end", "provider_checkpoint"},
    ("provider_status", "status"): {"rate_limited", "provider_error", "waiting"},
    ("fault", "kind"): {"declined", "cut_short", "uncertain", "refused"},
    ("session_ended", "settlement"): {
        "complete",
        "incomplete",
        "declined",
        "cut_short",
        "refused",
        "uncertain",
        "stopped",
        "fault",
    },
}
_TOKEN_TOTALS = {
    "input_tokens",
    "output_tokens",
    "cache_read_tokens",
    "cache_write_tokens",
    "reasoning_tokens",
}


def fact_matches(kind: str, name: str, typ: FactType, value: JsonValue) -> bool:
    if value is None:
        return typ.endswith("_or_null")
    base = typ.removesuffix("_or_null")
    if base == "hash":
        return isinstance(value, str) and re.fullmatch(r"sha256:[0-9a-f]{64}", value) is not None
    if base == "string":
        allowed = _STRINGS.get((kind, name))
        return isinstance(value, str) and (allowed is None or value in allowed)
    if base == "number":
        return type(value) is int or (isinstance(value, float) and math.isfinite(value))
    if base == "integer":
        return type(value) is int
    if base == "boolean":
        return type(value) is bool
    if base == "array":
        return isinstance(value, list) and all(isinstance(item, str) for item in value)
    if not isinstance(value, dict):
        return False
    if (kind, name) == ("model_call", "tokens_by_source"):
        return all(type(count) is int for count in value.values())
    if (kind, name) == ("turn_ended", "usage"):
        return value.keys() == _TOKEN_TOTALS and all(type(count) is int for count in value.values())
    if (kind, name) == ("output_submitted", "facts"):
        return all(_is_declared_value(item) for item in value.values())
    return True


def _is_declared_value(value: JsonValue) -> bool:
    return (
        isinstance(value, str | bool | int)
        or (isinstance(value, float) and math.isfinite(value))
        or (isinstance(value, list) and all(isinstance(item, str) for item in value))
    )
