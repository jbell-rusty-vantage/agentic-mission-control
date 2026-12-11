"""Bind installation status to the system operation spec for the API."""

from mission_control.application.edge.show_status import (
    InstallationStatus,
    ShowStatusReply,
    ShowStatusRequest,
)
from mission_control.application.system.system_surface import SPECS
from mission_control.domain.surface.edge_types import CallContext
from mission_control.domain.surface.operation_spec import Domain


class SystemHandlers:
    """Connect the system status operation to its reader."""

    def __init__(self, status: InstallationStatus) -> None:
        self.status = status

    async def system_status(self, call: CallContext, request: ShowStatusRequest) -> ShowStatusReply:
        """Report the installation release and service health."""
        return await self.status.show(call, request)


DOMAIN = Domain(
    name="system",
    title="System: installation status",
    question="Is this installation up, and which release and contract does it serve?",
    specs=SPECS,
    handlers=SystemHandlers,
    services={
        "system_status": "mission_control.application.edge.show_status:InstallationStatus.show",
    },
)
