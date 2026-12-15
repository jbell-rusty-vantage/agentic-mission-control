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
class LaunchDelegationRequest:
    agent: UUID
    agent_name: str
    action: Literal["allow_new_uncapped_paid_runs_for_24_hours", "revoke"]
    expected_version: int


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
    async def delegation(
        self, call: CallContext, data: LaunchDelegationRequest
    ) -> Mapping[str, JsonValue]: ...
    async def right(self, call: CallContext, request: RightRequest) -> Mapping[str, JsonValue]: ...
