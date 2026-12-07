"""Evaluate the ordered hooks carried by a sealed agent configuration."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from mission_control.domain.agents.lifecycle_events import (
    REFUSING_EVENTS,
    HookOutcome,
    LifecycleEvent,
    matches,
)
from mission_control.domain.engine.canonical_json import Hash
from mission_control.domain.engine.compiler.manifest_types import Ref
from mission_control.domain.json_value import JsonValue

if TYPE_CHECKING:
    from mission_control.domain.agents.agent_configuration import ConfigHook


@dataclass(frozen=True)
class HookSubject:
    event: LifecycleEvent
    subject: str | None
    arguments: Mapping[str, JsonValue] | None


@dataclass(frozen=True)
class HookRun:
    hook: Ref
    hash: Hash
    event: LifecycleEvent
    outcome: HookOutcome
    index: int
    reason: str | None = None
    before: Mapping[str, JsonValue] | None = None
    after: Mapping[str, JsonValue] | None = None


@dataclass(frozen=True)
class HooksOutcome:
    refused: bool
    text: str | None
    arguments: Mapping[str, JsonValue] | None
    runs: tuple[HookRun, ...]


class HookDefect(Exception):
    """An invalid hook reached execution in a sealed configuration."""


def apply_merge_patch(
    target: Mapping[str, JsonValue], patch: Mapping[str, JsonValue]
) -> dict[str, JsonValue]:
    """Apply an RFC 7386 object patch, preserving the inputs for the record."""
    result = dict(target)
    for key, value in patch.items():
        if value is None:
            result.pop(key, None)
        elif isinstance(value, dict):
            current = result.get(key)
            result[key] = apply_merge_patch(current if isinstance(current, dict) else {}, value)
        else:
            result[key] = value
    return result


def refusal_text(hook: Ref, reason: str) -> str:
    return f"Refused by hook `{hook}`: {reason}"


def run_hooks(hooks: Sequence[ConfigHook], at: HookSubject) -> HooksOutcome:
    runs: list[HookRun] = []
    arguments = at.arguments
    for index, hook in enumerate(hooks):
        if hook.on != at.event:
            continue
        if hook.match is not None and (at.subject is None or not matches(hook.match, at.subject)):
            continue
        if hook.action == "observe":
            runs.append(HookRun(hook.ref, hook.hash, at.event, "observed", index))
            continue
        if at.event not in REFUSING_EVENTS or arguments is None:
            raise HookDefect(hook.ref)
        if hook.action == "refuse" and hook.reason:
            runs.append(HookRun(hook.ref, hook.hash, at.event, "refused", index, hook.reason))
            return HooksOutcome(True, refusal_text(hook.ref, hook.reason), arguments, tuple(runs))
        if hook.action != "rewrite" or hook.patch is None:
            raise HookDefect(hook.ref)
        changed = apply_merge_patch(arguments, hook.patch)
        runs.append(
            HookRun(
                hook.ref, hook.hash, at.event, "rewrote", index, before=arguments, after=changed
            )
        )
        arguments = changed
    return HooksOutcome(False, None, arguments, tuple(runs))
