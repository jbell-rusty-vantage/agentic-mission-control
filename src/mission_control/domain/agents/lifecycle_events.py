"""Lifecycle events understood by agent configuration."""

from collections.abc import Mapping
from fnmatch import fnmatchcase
from typing import Literal, get_args

LifecycleEvent = Literal[
    "before_session",
    "after_session",
    "before_prompt",
    "before_model",
    "after_model",
    "before_tool",
    "after_tool",
    "before_shell",
    "after_shell",
    "before_mcp",
    "after_mcp",
    "before_file_edit",
    "after_file_edit",
    "before_compaction",
    "after_compaction",
    "before_subagent",
    "after_subagent",
    "after_turn",
]

LIFECYCLE_EVENTS: tuple[LifecycleEvent, ...] = get_args(LifecycleEvent)
REFUSING_EVENTS: frozenset[LifecycleEvent] = frozenset(
    {"before_tool", "before_shell", "before_mcp", "before_file_edit"}
)
MAX_MATCH = 200
DEFAULT_HOOK_SECONDS = 30
MAX_HOOK_SECONDS = 600

HookAction = Literal["observe", "refuse", "rewrite"]
HookOutcome = Literal["observed", "refused", "rewrote"]
SUBJECT: Mapping[LifecycleEvent, str | None] = {
    "before_session": None,
    "after_session": None,
    "before_prompt": None,
    "before_model": "model_ref",
    "after_model": "model_ref",
    "before_tool": "tool_name",
    "after_tool": "tool_name",
    "before_shell": "command",
    "after_shell": "command",
    "before_mcp": "tool_name",
    "after_mcp": "tool_name",
    "before_file_edit": "file_path",
    "after_file_edit": "file_path",
    "before_compaction": None,
    "after_compaction": None,
    "before_subagent": "subagent_name",
    "after_subagent": "subagent_name",
    "after_turn": None,
}


def cell_key(event: LifecycleEvent) -> str:
    return f"hook_at_{event}"


def matches(pattern: str, subject: str) -> bool:
    """Only * and ? are metacharacters, even for paths on Windows."""
    return fnmatchcase(subject, pattern.replace("[", "[[]"))
