"""Bind variable inputs to a goal and keep a local, credential-scoped receipt journal."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from importlib.resources import files
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field

from . import Payload
from .catalog import Refused

Name = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,96}$")]


class Turn(BaseModel):
    """One explicit effect in a goal session. Only the resolved args go to OpenAI."""

    model_config = ConfigDict(extra="forbid", strict=True)
    session: Name
    goal: str = Field(min_length=1)
    step: Name
    call: str
    args: dict[str, Any] = Field(default_factory=dict)
    variables: dict[str, Any] = Field(default_factory=dict)

    def resolve(self, receipts: Payload) -> Payload:
        """Substitute typed values without evaluating templates or interpreting variable contents."""

        def expand(value: Any) -> Any:
            if isinstance(value, list):
                return [expand(item) for item in value]
            if not isinstance(value, dict):
                return value
            if value == {"$goal": True}:
                return self.goal
            if value.keys() == {"$var"}:
                name = value["$var"]
                if not isinstance(name, str) or name not in self.variables:
                    raise Refused("Variable was not supplied.")
                return self.variables[name]
            if value.keys() == {"$receipt"}:
                reference = value["$receipt"]
                if not isinstance(reference, str):
                    raise Refused("Expected a step.field receipt reference.")
                step, _, field = reference.partition(".")
                previous = receipts.get(step, {})
                if not previous.get(field) or field not in RECEIPT_IDS:
                    raise Refused("No such provider ID in this session.")
                return previous[field]
            return {key: expand(item) for key, item in value.items()}

        args = expand(self.args)
        if not isinstance(args, dict):
            raise Refused("SDK arguments must be an object.")
        return args


RECEIPT_IDS = {"id", "input_file_id", "output_file_id", "error_file_id", "container_id"}


def digest(value: str) -> str:
    """Use fingerprints for key and goal isolation. Neither value belongs in the journal."""
    return hashlib.sha256(value.encode()).hexdigest()


def _statement(name: str) -> str:
    return files("mc_openai").joinpath("sql", name + ".sql").read_text(encoding="utf-8")


class Journal:
    """Reserve each step before the network boundary, including across concurrent CLI calls."""

    def __init__(self, connection: sqlite3.Connection, key: str):
        self.db = connection
        self.scope = digest(key)
        self.db.execute(_statement("create_steps"))

    def history(self, session: str, goal: str | None = None) -> Payload:
        """Read only this operator's receipts, optionally verifying the immutable goal."""
        rows = self.db.execute(
            _statement("history"),
            (self.scope, session),
        )
        result = {}
        for fingerprint, step, method, started, receipt in rows:
            if goal is not None and digest(goal) != fingerprint:
                raise Refused("This session already has a different goal.")
            result[step] = {"call": method, "started": started, **json.loads(receipt)}
        return result

    def reserve(self, turn: Turn) -> None:
        """A crash leaves an uncertain attempt. Never silently spend again."""
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            if turn.step in self.history(turn.session, turn.goal):
                raise Refused("Step already attempted. Inspect history before a new step.")
            self.db.execute(
                _statement("reserve"),
                (
                    self.scope,
                    turn.session,
                    digest(turn.goal),
                    turn.step,
                    turn.call,
                    json.dumps({"state": "pending_or_unknown"}),
                ),
            )

    def save(self, turn: Turn, receipt: Payload) -> None:
        """Checkpoint uploaded file IDs even if subsequent batch submission fails."""
        with self.db:
            self.db.execute(
                _statement("save"),
                (json.dumps(receipt), self.scope, turn.session, turn.step),
            )
