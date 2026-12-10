"""Read persisted operation grants and enforce them on the common dispatch path."""

from collections.abc import Mapping

from mission_control.application.edge.edge_codes import edge_refusal
from mission_control.application.edge.owner_authority import OwnerAuthority
from mission_control.application.edge.request_verifier import PrincipalRow
from mission_control.domain.surface.edge_types import (
    CallContext,
    JsonValue,
    OperationEntry,
    PrincipalId,
    Refusal,
)


class ScopedPrincipalGrants(OwnerAuthority):
    async def resolve(self, row: PrincipalRow, subject: PrincipalId) -> Mapping[str, JsonValue]:
        if row.operations is None:
            return await super().resolve(row, subject)
        return {"grant": "scoped", "operations": list(row.operations)}

    async def allows(
        self, call: CallContext, entry: OperationEntry, request: object
    ) -> Refusal | None:
        if call.authority_reader.allows(entry.name):
            return None
        return edge_refusal("KIND_NOT_ALLOWED", entry.name, kind=call.actor_chain[-1].kind)
