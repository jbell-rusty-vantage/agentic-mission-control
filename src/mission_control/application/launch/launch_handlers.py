"""Bind the six launch operation specs to their LaunchGate calls.

Materialize gives these methods to the dispatcher. The methods pass back the
gate's replies and refusals.
"""

from mission_control.application.launch.launch_gate import LaunchGate
from mission_control.application.launch.launch_surface import SPECS
from mission_control.domain.launch.launch_types import (
    ApproveReply,
    ApproveRequest,
    RevokeApprovalReply,
    RevokeApprovalRequest,
    ShowApprovalReply,
    ShowApprovalRequest,
    ShowLaunchPlanReply,
    ShowLaunchPlanRequest,
    StartReply,
    StartRequest,
    SubmitReply,
    SubmitRequest,
)
from mission_control.domain.surface.edge_types import CallContext, Refusal
from mission_control.domain.surface.operation_spec import Domain


class LaunchHandlers:
    """Run each launch operation with one call to LaunchGate, and pass back what it returns.

    Used by the dispatcher through the bound methods materialize supplies.
    Calls LaunchGate. See spec 04 A1, A4, A5.
    """

    def __init__(self, gate: LaunchGate) -> None:
        """Hold the launch gate shared by the API bootstrap."""
        self.gate = gate

    async def launch_submit(
        self, call: CallContext, request: SubmitRequest
    ) -> SubmitReply | tuple[Refusal, ...]:
        """Seal a composed workflow with its inputs and open its approval."""
        return await self.gate.submit(
            manifest=request.manifest,
            workflow_id=request.workflow_id,
            lock_hash=request.lock_hash,
            inputs=request.inputs,
            call=call,
            record_source=request.record_source,
            memory_enabled=request.memory_enabled,
        )

    async def launch_plan(
        self, call: CallContext, request: ShowLaunchPlanRequest
    ) -> ShowLaunchPlanReply | Refusal:
        """Read the plan of a sealed run, whole or by section."""
        return await self.gate.show_launch_plan(call=call, request=request)

    async def launch_approval(
        self, call: CallContext, request: ShowApprovalRequest
    ) -> ShowApprovalReply | Refusal:
        """Read an approval’s state and the link a person opens to answer it."""
        return await self.gate.show_approval(call=call, request=request)

    async def launch_approve(
        self, call: CallContext, request: ApproveRequest
    ) -> ApproveReply | Refusal:
        """Record a person’s answer for the configuration and plan they saw."""
        return await self.gate.approve(call=call, request=request)

    async def launch_revoke_approval(
        self, call: CallContext, request: RevokeApprovalRequest
    ) -> RevokeApprovalReply | Refusal:
        """Revoke an approval so it can no longer start a run."""
        return await self.gate.revoke_approval(call=call, request=request)

    async def launch_start(self, call: CallContext, request: StartRequest) -> StartReply | Refusal:
        """Start a sealed run whose launch is approved."""
        return await self.gate.start(call=call, request=request)


GATE = "mission_control.application.launch.launch_gate:LaunchGate."

DOMAIN = Domain(
    name="launch",
    title="Launch: seal, approve and start a run",
    question="What will this run do and cost, and may it start?",
    specs=SPECS,
    handlers=LaunchHandlers,
    services={
        "launch_submit": GATE + "submit",
        "launch_plan": GATE + "show_launch_plan",
        "launch_approval": GATE + "show_approval",
        "launch_approve": GATE + "approve",
        "launch_revoke_approval": GATE + "revoke_approval",
        "launch_start": GATE + "start",
    },
)
