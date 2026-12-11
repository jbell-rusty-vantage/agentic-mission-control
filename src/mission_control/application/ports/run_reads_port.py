"""Define the persisted run reads that RunReader needs from the run ledger."""

from typing import Protocol
from uuid import UUID

from mission_control.application.engine.run_reads import (
    ListUnitsReply,
    ListUnitsRequest,
    ShowRunReply,
)
from mission_control.application.engine.task_rounds import PacketReply, PacketRequest
from mission_control.application.launch.launch_rows import LaunchScope
from mission_control.domain.surface.edge_types import CallContext


class RunReadsPort(Protocol):
    """Read the run overview, a page of units or a frozen review packet."""

    async def show_run(self, scope: LaunchScope, run_id: UUID) -> ShowRunReply | None:
        """Read a run overview in the given tenant and application."""
        ...

    async def list_units(
        self, scope: LaunchScope, request: ListUnitsRequest
    ) -> ListUnitsReply | None:
        """Read one page of the scoped run's units."""
        ...

    async def task_round(self, call: CallContext, request: PacketRequest) -> PacketReply | None:
        """Read a frozen review packet visible to the caller."""
        ...
