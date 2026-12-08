"""Apply the sealed pressure policy and keep obligations separate from model-written text."""

from collections.abc import Mapping, Sequence

from mission_control.application.ports.provider_port import KeepBlock, KeeperAsk, ProviderRefused
from mission_control.domain.context.window_rules import WindowSettings, choose_cut
from mission_control.domain.engine.canonical_json import write_canonical
from mission_control.domain.json_value import JsonValue


class SessionWindowKeeper:
    def __init__(
        self,
        settings: WindowSettings,
        *,
        child: bool,
        address: str,
        session: int,
        inputs: Sequence[Mapping[str, JsonValue]],
        feedback: JsonValue,
    ) -> None:
        self.settings = settings
        self.child = child
        self.sections: dict[str, JsonValue] = {
            "situation": {"address": address, "session": session},
            "inputs": [dict(item) for item in inputs],
            "feedback": feedback,
        }
        self.first = True
        self.count = 0
        self.reason: str | None = None

    def observe(self, first: bool, count: int, owed: Sequence[str], checklist: JsonValue) -> None:
        self.first, self.count = first, count
        self.sections.update(owed=list(owed), checklist=checklist)

    async def after_call(self, usage: Mapping[str, int]) -> KeeperAsk | None:
        move = self.settings.move(
            usage.get("input_tokens", 0), first=self.first, count=self.count, child=self.child
        )
        if move is None:
            return None
        if move == "exhausted":
            raise ProviderRefused("WINDOW_EXHAUSTED", "child" if self.child else "first_call")
        self.reason = move
        block = KeepBlock(write_canonical(self.sections).decode())
        return KeeperAsk("compact" if move == "compact" else "relay", block)

    async def cut(self, messages: Sequence[Mapping[str, JsonValue]]) -> str | None:
        index = choose_cut(messages, self.settings.working_window // 10)
        return str(messages[index]["id"]) if index is not None else None
