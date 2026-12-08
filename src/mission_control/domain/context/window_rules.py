"""Chapter 11 pressure thresholds and a cut that keeps tool exchanges together."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from mission_control.domain.engine.canonical_json import write_canonical
from mission_control.domain.json_value import JsonValue


@dataclass(frozen=True)
class WindowSettings:
    working_window: int = 200_000
    mode: Literal["compact", "relay"] = "compact"
    offload_size: int = 20_000

    def move(
        self, occupancy: int, *, first: bool, count: int, child: bool
    ) -> Literal["compact", "hard_line", "mode", "compactions", "exhausted"] | None:
        if occupancy < self.working_window * 70 // 100:
            return None
        hard = occupancy >= self.working_window * 85 // 100
        if first and hard:
            return "exhausted"
        if child:
            return "compact"
        if hard:
            return "hard_line"
        if self.mode == "relay":
            return "mode"
        return "compactions" if count >= 2 else "compact"


def message_text(message: Mapping[str, JsonValue]) -> str:
    content = message.get("content", "")
    if isinstance(content, list):
        content = "\n".join(
            str(b["text"]) if isinstance(b, dict) and "text" in b else write_canonical(b).decode()
            for b in content
        )
    text = str(content)
    if message.get("tool_calls"):
        text += "\n" + write_canonical(message["tool_calls"]).decode()
    return text


def choose_cut(messages: Sequence[Mapping[str, JsonValue]], keep_tokens: int) -> int | None:
    index, kept = len(messages), 0
    while index and kept < keep_tokens:
        index -= 1
        kept += (len(message_text(messages[index]).encode()) + 3) // 4
    while index and messages[index]["type"] == "tool":
        index -= 1
    return index or None
