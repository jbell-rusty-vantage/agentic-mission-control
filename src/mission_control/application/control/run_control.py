"""Record run stops and limit changes for ControlHandlers, then wake the engine."""

from mission_control.application.control.receipt_refusals import LIMIT_NOT_EXTENDED, WHY_OF_STATE
from mission_control.application.engine.run_reads import (
    ExtendLimitRequest,
    LimitReply,
    ProbeEffectReply,
    ProbeEffectRequest,
    RetryAgentReply,
    RetryAgentRequest,
    ShowRunRequest,
    StopRunReply,
)
from mission_control.application.ports.run_reads_port import RunControlPort
from mission_control.application.ports.run_starter_port import Wake
from mission_control.application.refusals import RefusalFactory
from mission_control.domain.surface.edge_types import CallContext, Refusal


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
            # The contract function answers nothing for a run that is absent, not yours, or not
            # active or paused: one answer, which does not say which (U21's walk found an ended
            # run refused RUN_NOT_FOUND, which was untrue).
            return self.refusals.make(
                "TARGET_UNAVAILABLE",
                why="No active or paused run of that id is yours to stop.",
            )
        for scope in stopped.scopes:
            await self.wake(call.application, request.run_id, scope)
        return stopped

    async def probe_effect(
        self, call: CallContext, request: ProbeEffectRequest
    ) -> ProbeEffectReply | Refusal:
        """Ask for another observation of an effect already handed off.

        Args:
            call: Verified caller and scope.
            request: Run, stage, uncertain attempt and displayed position.
        """
        result = await self.rows.probe_effect(call, request)
        if result is None:
            return self.refusals.make(
                "TARGET_CHANGED",
                reason="stale_or_ineligible",
                why="Only the sponsor of an active selected run can check a held top-level "
                "effect with a status endpoint. Refresh the run position and uncertain attempt.",
            )
        await self.wake(call.application, request.run_id, "")
        return result

    async def retry_agent(
        self, call: CallContext, request: RetryAgentRequest
    ) -> RetryAgentReply | Refusal:
        """Schedule a fresh attempt for an isolated agent after a fault.

        Args:
            call: Verified caller and scope.
            request: Run, stage, faulted attempt and displayed position.
        """
        result = await self.rows.retry_agent(call, request)
        if result is None:
            return self.refusals.make(
                "TARGET_CHANGED",
                reason="stale_or_ineligible",
                why="Only the sponsor can retry a faulted top-level agent with an isolated "
                "session, immutable launch inputs and no output revisions or external tools. "
                "Check the run position and faulted attempt.",
            )
        await self.wake(call.application, request.run_id, "")
        return result

    async def extend_limit(
        self, call: CallContext, request: ExtendLimitRequest
    ) -> LimitReply | Refusal:
        """Raise a held map or loop limit at the displayed run position.

        Args:
            call: Verified caller and scope.
            request: Run, container, displayed position and new limit.
        """
        result = await self.rows.extend_limit(call, request)
        if result is None:
            return self.refusals.make(
                "TARGET_CHANGED",
                reason=LIMIT_NOT_EXTENDED,
                why=WHY_OF_STATE[LIMIT_NOT_EXTENDED],
            )
        if result.receipt:
            await self.wake(call.application, request.run_id, str(result.receipt["scope"]))
        return result
