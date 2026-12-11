"""Persist a principal revocation in the caller's tenant."""

from typing import Protocol

from mission_control.application.launch.launch_rows import LaunchScope
from mission_control.domain.launch.launch_types import RevokePrincipalReply
from mission_control.domain.surface.edge_types import CallContext, PrincipalId


class PrincipalRevokerPort(Protocol):
    """Storage contract for cutting off a principal's credentials."""

    async def revoke_principal(
        self, scope: LaunchScope, principal: PrincipalId, call: CallContext
    ) -> RevokePrincipalReply:
        """Revoke the principal or report its absence, recording the caller for audit."""
        ...
