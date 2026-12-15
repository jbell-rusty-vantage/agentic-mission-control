"""Scoped storage for person pages and their installation-scoped credential lookup."""

from collections.abc import Mapping
from typing import Any, cast
from uuid import UUID

from mission_control.adapters.postgres.scope import LoginPool, Scope
from mission_control.adapters.postgres.wrappers import functions
from mission_control.application.people.page_acts import LaunchDelegationRequest, RightRequest
from mission_control.domain.json_value import JsonValue
from mission_control.domain.surface.edge_types import CallContext, TenantId


class PostgresPeople:
    def __init__(self, pool: LoginPool, *, steer_operation: str | None = None) -> None:
        self.pool = pool
        # The control command's published name: a takeover needs the right to steer the run, as
        # a command does. Given by the composition root; adapters import no specs.
        self.steer_operation = steer_operation

    async def act(
        self,
        call: CallContext,
        mode: str,
        act_id: UUID | None,
        name: str,
        fields: Mapping[str, JsonValue],
    ) -> dict[str, Any]:
        result = await functions.person_act(
            self.pool,
            Scope(call.tenant, call.application),
            mode,
            call.subject,
            call.actor_chain[-1].principal,
            act_id,
            call.request_id,
            name,
            dict(fields),
        )
        return cast(dict[str, JsonValue], result or {"state": "unavailable"})

    async def delegation(self, call: CallContext, data: LaunchDelegationRequest) -> dict[str, Any]:
        authority = call.authority_reader
        if not authority.act or not authority.passkey:
            return {"state": "unavailable"}
        result = await functions.set_launch_delegation(
            self.pool,
            Scope(call.tenant, call.application),
            call.subject,
            UUID(authority.act),
            UUID(authority.passkey),
            call.operation_name(),
            {
                "agent": str(data.agent),
                "agent_name": data.agent_name,
                "action": data.action,
                "expected_version": data.expected_version,
            },
        )
        return result or {"state": "unavailable"}

    async def right(self, call: CallContext, data: RightRequest) -> dict[str, Any]:
        result = await functions.change_workflow_right(
            self.pool,
            Scope(call.tenant, call.application),
            data.workflow_id,
            call.subject,
            data.person,
            data.right,
            data.enabled,
        )
        return result or {"state": "unavailable"}

    async def find(self, method: str, value: str) -> dict[str, Any] | None:
        return cast(
            dict[str, Any] | None, await functions.find_ceremony_person(self.pool, method, value)
        )

    async def enrol(
        self, row: dict[str, Any], token: str, credential: str, key: str, counter: int
    ) -> UUID | None:
        value = await functions.enrol_person_passkey(
            self.pool,
            Scope(TenantId(UUID(row["tenant"])), row["application"]),
            UUID(row["id"]),
            token,
            credential,
            key,
            counter,
        )

        return cast(UUID | None, value)

    async def confirm(
        self,
        row: dict[str, Any],
        state: str,
        purpose: str,
        counter: int,
        accepted: bool,
        act: UUID | None,
    ) -> bool:
        value = await functions.confirm_person_passkey(
            self.pool,
            Scope(TenantId(UUID(row["tenant"])), row["application"]),
            UUID(row["passkey"]),
            UUID(row["id"]),
            state,
            purpose,
            counter,
            accepted,
            act,
        )

        return bool(value)

    async def transfer(
        self,
        call: CallContext,
        mode: str,
        act: str | None,
        value: dict[str, Any],
        observed: dict[str, Any],
    ) -> dict[str, Any]:
        if self.steer_operation is None:
            raise RuntimeError("A takeover is checked only by people given the steer right's name")
        result = await functions.sandbox_transfer(
            self.pool,
            Scope(call.tenant, call.application),
            mode,
            call.subject,
            call.operation_name(),
            self.steer_operation,
            UUID(act) if act else None,
            value,
            observed,
        )
        return result or {"state": "unavailable"}
