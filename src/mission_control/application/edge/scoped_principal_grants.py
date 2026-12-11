"""Read persisted operation grants and enforce them on the common dispatch path."""

from collections.abc import Mapping

from mission_control.application.edge.edge_codes import edge_refusal
from mission_control.application.edge.owner_authority import OwnerAuthority
from mission_control.application.edge.request_verifier import PrincipalRow
from mission_control.domain.surface.edge_types import (
    CallContext,
    JsonValue,
    PrincipalId,
    Refusal,
)
from mission_control.domain.surface.materialize import BoundOperation


class ScopedPrincipalGrants(OwnerAuthority):
    """Resolve scoped grants and check calls against the stored published names."""

    async def resolve(self, row: PrincipalRow, subject: PrincipalId) -> Mapping[str, JsonValue]:
        """Read the persisted allowlist or resolve the ordinary owner grant."""
        if row.operations is None:
            return await super().resolve(row, subject)
        return {"grant": "scoped", "operations": list(row.operations)}

    async def allows(
        self, call: CallContext, operation: BoundOperation, request: object
    ) -> Refusal | None:
        """Check whether this grant allows the published operation."""
        if call.authority_reader.allows(operation.published_name):
            return None
        return edge_refusal(
            "KIND_NOT_ALLOWED", operation.published_name, kind=call.actor_chain[-1].kind
        )
