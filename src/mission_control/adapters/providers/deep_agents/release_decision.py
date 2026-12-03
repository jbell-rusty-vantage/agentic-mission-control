"""Bind a logical drive's approval to the interrupt occurrences it was given."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.pregel._utils import is_xxh3_128_hexdigest
from langgraph.types import StateSnapshot

from mission_control.domain.engine.canonical_json import hash_canonical


def _questions(state: StateSnapshot) -> dict[str, str]:
    # The path and prompt identify a counterpart only at the initial fork. Every
    # subsequent comparison uses the immutable package-issued interrupt ID.
    return {
        question.id: hash_canonical([task.path, index, question.value])
        for task in state.tasks
        for index, question in enumerate(task.interrupts)
    }


class ReleaseDecision:
    def __init__(
        self, saver: BaseCheckpointSaver[int], anchor: RunnableConfig, selection: str, drive: int
    ) -> None:
        self.saver = saver
        self.anchor = anchor
        self.task = str(uuid5(NAMESPACE_URL, f"mission-control:release:{selection}:{drive}"))
        self.intent: dict[str, Any] = {}
        self.bound: dict[str, str] | None = None

    async def _read(self) -> None:
        saved = await self.saver.aget_tuple(self.anchor)
        if saved is None:
            raise ValueError("The release's selected checkpoint is missing")
        fields = {
            channel: value
            for task, channel, value in saved.pending_writes or ()
            if task == self.task
        }
        self.intent = fields.get("mc_release_intent", {})
        self.bound = fields.get("mc_release_targets")

    async def start(self, release: Mapping[str, Any], state: StateSnapshot, *, fresh: bool) -> None:
        await self._read()
        if self.intent:
            return
        questions = _questions(state)
        keyed = all(is_xxh3_128_hexdigest(key) for key in release)
        if keyed:
            questions = (
                {key: questions[key] for key in release}
                if release.keys() <= questions.keys()
                else {}
            )
        elif len(questions) != 1:
            questions = {}
        intent = {
            "decision": hash_canonical(release),
            "questions": questions,
            "keyed": keyed,
            "fresh": fresh,
        }
        # Non-negative write slots are insert-once. Read back their committed values
        # so even a repeated activity uses the first receipt.
        await self.saver.aput_writes(self.anchor, [("mc_release_intent", intent)], self.task)
        await self._read()

    async def command(
        self, release: Mapping[str, Any], state: StateSnapshot
    ) -> dict[str, Any] | None:
        if self.intent["decision"] != hash_canonical(release):
            return None
        pending = _questions(state)
        if self.bound is None:
            targets = {}
            for before, signature in self.intent["questions"].items():
                if before in pending and pending[before] == signature:
                    targets[before] = before
                elif self.intent["fresh"]:
                    matches = [key for key, value in pending.items() if value == signature]
                    if len(matches) == 1:
                        targets[before] = matches[0]
            if targets.keys() != self.intent["questions"].keys():
                targets = {}
            await self.saver.aput_writes(
                self.anchor,
                [("mc_release_intent", self.intent), ("mc_release_targets", targets)],
                self.task,
            )
            await self._read()
        # A lost activity result may leave a different question at the same task path.
        # Send only the bound IDs that are still pending, even for unkeyed decisions.
        answers = {
            target: release[before] if self.intent["keyed"] else dict(release)
            for before, target in (self.bound or {}).items()
            if target in pending
        }
        return answers or None
