"""Stage the exact parameters that a person will see and confirm."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal, Protocol
from uuid import UUID

from mission_control.domain.json_value import JsonValue
from mission_control.domain.surface.edge_types import CallContext


@dataclass(frozen=True)
class ActRequest:
    operation: str
    fields: Mapping[str, JsonValue]


@dataclass(frozen=True)
class ActLookup:
    id: UUID


@dataclass(frozen=True)
class RightRequest:
    workflow_id: UUID
    person: UUID
    right: Literal["read", "review", "steer"]
    enabled: bool


@dataclass(frozen=True)
class PersonReply:
    receipt: Mapping[str, JsonValue]


class ActRows(Protocol):
    async def act(
        self,
        call: CallContext,
        mode: str,
        act_id: UUID | None,
        name: str,
        fields: Mapping[str, JsonValue],
    ) -> Mapping[str, JsonValue]: ...
    async def right(self, call: CallContext, request: RightRequest) -> Mapping[str, JsonValue]: ...


SIGNED_OPERATIONS = frozenset(
    {
        "resolve_review",
        "choose_line",
        "begin_takeover",
        "return_takeover",
        "raise_budget",
        "approve",
        "change_workflow_right",
        "accept_command",
        "apply_request_answer",
        "configure_run_budget_policy",
        "apply_rewind",
        "fork_at_point",
    }
)
