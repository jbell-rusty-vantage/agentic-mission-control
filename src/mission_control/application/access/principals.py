"""Revoke credentials through the tenant's principal store."""

from mission_control.application.launch.launch_rows import scope_of
from mission_control.application.ports.principal_revoker_port import PrincipalRevokerPort
from mission_control.domain.launch.launch_types import RevokePrincipalReply, RevokePrincipalRequest
from mission_control.domain.surface.edge_types import CallContext


class Principals:
    """Revoke a principal within the caller's tenant and application."""

    def __init__(self, rows: PrincipalRevokerPort) -> None:
        self.rows = rows

    async def revoke(
        self, call: CallContext, request: RevokePrincipalRequest
    ) -> RevokePrincipalReply:
        """Revoke the named principal and return its revocation state."""
        return await self.rows.revoke_principal(scope_of(call), request.principal_id, call)
