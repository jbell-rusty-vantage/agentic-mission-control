"""Define the run ledger operations used by RunReader and RunControl."""

from typing import Protocol
from uuid import UUID

from mission_control.application.engine.run_reads import (
    ExtendLimitRequest,
    LimitReply,
    ListUnitsReply,
    ListUnitsRequest,
    ProbeEffectReply,
    ProbeEffectRequest,
    RetryAgentReply,
    RetryAgentRequest,
    ShowRunReply,
    StopRunReply,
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


class RunControlPort(Protocol):
    """Persist run stops and updates to held container limits."""

    async def request_stop(self, call: CallContext, run_id: UUID) -> StopRunReply | None:
        """Record a stop for a run visible to the caller."""
        ...

    async def probe_effect(
        self, call: CallContext, request: ProbeEffectRequest
    ) -> ProbeEffectReply | None:
        """Request a status lookup for an uncertain effect at the displayed position."""
        ...

    async def retry_agent(
        self, call: CallContext, request: RetryAgentRequest
    ) -> RetryAgentReply | None:
        """Queue an eligible isolated agent after sponsor intervention."""
        ...

    async def extend_limit(
        self, call: CallContext, request: ExtendLimitRequest
    ) -> LimitReply | None:
        """Raise the limit if the container is still held at the displayed position; None when
        the run moved on or the container holds no limit to extend."""
        ...
