"""Record run stops and limit changes for ControlHandlers, then wake the engine."""

from mission_control.application.engine.run_reads import (
    ExtendLimitRequest,
    LimitReply,
    ShowRunRequest,
    StopRunReply,
)
from mission_control.application.ports.run_reads_port import RunControlPort
from mission_control.application.ports.run_starter_port import Wake
from mission_control.application.refusals import RefusalFactory
from mission_control.domain.surface.edge_types import CallContext, Refusal

# The contract stores the limit as a PostgreSQL integer and the position as a bigint.
MAX_LIMIT = 2**31 - 1
POSITION_UPPER_BOUND = 2**63


class RunControl:
    """Stop a run or raise a held container limit before notifying its scheduler."""

    def __init__(self, rows: RunControlPort, refusals: RefusalFactory, wake: Wake) -> None:
        self.rows = rows
        self.refusals = refusals
        self.wake = wake

    async def stop(self, call: CallContext, request: ShowRunRequest) -> StopRunReply | Refusal:
        """Record a stop and wake each affected scope.

        Args:
            call: Verified caller and scope.
            request: Run to stop.
        """
        stopped = await self.rows.request_stop(call, request.run_id)
        if stopped is None:
            return self.refusals.make("RUN_NOT_FOUND")
        for scope in stopped.scopes:
            await self.wake(call.application, request.run_id, scope)
        return stopped

    async def extend_limit(self, call: CallContext, request: ExtendLimitRequest) -> LimitReply:
        """Raise a held map or loop limit at the displayed run position.

        Args:
            call: Verified caller and scope.
            request: Run, container, displayed position and new limit.
        """
        if not 0 < request.limit <= MAX_LIMIT or not 0 <= request.position < POSITION_UPPER_BOUND:
            return LimitReply(state="stale_or_ineligible", receipt=None)
        result = await self.rows.extend_limit(call, request)
        if result.receipt:
            await self.wake(call.application, request.run_id, str(result.receipt["scope"]))
        return result
