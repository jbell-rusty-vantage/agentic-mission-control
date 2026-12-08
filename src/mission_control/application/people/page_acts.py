"""Stage the exact parameters that a person will see and confirm."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal, Protocol
from uuid import UUID

from mission_control.domain.json_value import JsonValue
from mission_control.domain.surface.edge_types import CallContext, OperationEntry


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


def person_operations(rows: ActRows) -> tuple[OperationEntry, ...]:
    async def request(call: CallContext, data: ActRequest) -> PersonReply:
        if data.operation not in SIGNED_OPERATIONS:
            return PersonReply({"state": "unavailable"})
        return PersonReply(await rows.act(call, "request", None, data.operation, data.fields))

    async def show(call: CallContext, data: ActLookup) -> PersonReply:
        return PersonReply(await rows.act(call, "show", data.id, "", {}))

    async def right(call: CallContext, data: RightRequest) -> PersonReply:
        if call.transport != "page" or not call.authority.get("passkey"):
            return PersonReply({"state": "fresh_assertion_required"})
        return PersonReply(await rows.right(call, data))

    return (
        OperationEntry(
            "request_act",
            "act",
            frozenset({"agent", "person"}),
            False,
            ("mc.human-review",),
            "People",
            ActRequest,
            PersonReply,
            "Prepare an exact operation for the represented person to inspect and confirm.",
            "people",
            frozenset({"api", "mcp", "cli", "page"}),
            None,
            request,
        ),
        OperationEntry(
            "show_act",
            "read",
            frozenset({"person"}),
            True,
            ("mc.human-review",),
            "People",
            ActLookup,
            PersonReply,
            "Read the signed-in person's pending action and its original result.",
            None,
            frozenset({"api", "page"}),
            None,
            show,
        ),
        OperationEntry(
            "change_workflow_right",
            "act",
            frozenset({"person"}),
            True,
            ("mc.human-review",),
            "People",
            RightRequest,
            PersonReply,
            "Change one person's review, read or steer right on the displayed workflow.",
            None,
            frozenset({"page"}),
            None,
            right,
        ),
    )
