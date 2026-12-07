"""Lifecycle events understood by agent configuration."""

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
