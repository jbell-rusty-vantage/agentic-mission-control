"""The seven operations owned by the Launch gate (04, 7.6)."""

from collections.abc import Mapping
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from mission_control.application.launch.launch_gate import LaunchGate
from mission_control.domain.engine.compiler.findings import Refusal
from mission_control.domain.launch import launch_types as t
from mission_control.domain.surface.edge_types import CallContext, Handler, OperationEntry


def make_launch_operations(gate: "LaunchGate") -> tuple[OperationEntry, ...]:
    from mission_control.application.launch.workflow_publication import publish

    async def publish_workflow(
        call: CallContext, request: t.PublishWorkflowRequest
    ) -> t.PublishedWorkflow | Refusal:
        return await publish(gate, call, request)

    async def submit(
        call: CallContext, request: t.SubmitRequest
    ) -> t.SubmitReply | tuple[Refusal, ...]:
        return await gate.submit(
            request.manifest,
            request.workflow_id,
            request.lock_hash,
            request.inputs,
            call,
            request.record_source,
            request.memory_enabled,
        )

    return _entries(
        {
            "submit": submit,
            "publish_workflow": publish_workflow,
            "show_launch_plan": gate.show_launch_plan,
            "show_approval": gate.show_approval,
            "approve": gate.approve,
            "revoke_approval": gate.revoke_approval,
            "start": gate.start,
            "revoke_principal": gate.revoke_principal,
        }
    )


def launch_entries(handler: Handler) -> tuple[OperationEntry, ...]:
    return _entries(
        dict.fromkeys(
            (
                "submit",
                "publish_workflow",
                "show_launch_plan",
                "show_approval",
                "approve",
                "revoke_approval",
                "start",
                "revoke_principal",
            ),
            handler,
        )
    )


def _entries(handlers: Mapping[str, Handler]) -> tuple[OperationEntry, ...]:
    return (
        OperationEntry(
            "publish_workflow",
            "act",
            frozenset(("person",)),
            True,
            ("mc.mission-compose-launch",),
            "Launch gate",
            t.PublishWorkflowRequest,
            t.PublishedWorkflow,
            "Publish an approved workflow configuration and its typed interface "
            "at an immutable catalog version.",
            None,
            frozenset(("api",)),
            None,
            handlers["publish_workflow"],
        ),
        OperationEntry(
            "submit",
            "act",
            frozenset(("person", "agent")),
            False,
            ("mc.catalog-selection", "mc.mission-compose-launch"),
            "Launch gate",
            t.SubmitRequest,
            t.SubmitReply,
            (
                "Submit a checked workflow with its inputs for launch. Returns the "
                "launch plan's hash and summary and the pending approval a person "
                "must answer."
            ),
            "launch_and_watch",
            frozenset(("api", "mcp", "cli")),
            "manifest",
            handlers["submit"],
        ),
        OperationEntry(
            "show_launch_plan",
            "read",
            frozenset(("person", "agent")),
            False,
            ("mc.mission-compose-launch",),
            "Launch gate",
            t.ShowLaunchPlanRequest,
            t.ShowLaunchPlanReply,
            "Show the launch plan of a sealed run, whole or by section.",
            "launch_and_watch",
            frozenset(("api", "mcp", "cli")),
            None,
            handlers["show_launch_plan"],
        ),
        OperationEntry(
            "show_approval",
            "read",
            frozenset(("person", "agent")),
            False,
            ("mc.mission-compose-launch",),
            "Launch gate",
            t.ShowApprovalRequest,
            t.ShowApprovalReply,
            "Show an approval's state, its short code and the link a person opens to answer it.",
            "launch_and_watch",
            frozenset(("api", "mcp", "cli")),
            None,
            handlers["show_approval"],
        ),
        OperationEntry(
            "approve",
            "act",
            frozenset(("person",)),
            True,
            ("mc.human-review", "mc.mission-compose-launch"),
            "Launch gate",
            t.ApproveRequest,
            t.ApproveReply,
            "Answer a pending approval as a person: yes or no, for the hash you were shown.",
            None,
            frozenset(("api", "page")),
            None,
            handlers["approve"],
        ),
        OperationEntry(
            "revoke_approval",
            "act",
            frozenset(("person",)),
            True,
            ("mc.human-review", "mc.mission-compose-launch"),
            "Launch gate",
            t.RevokeApprovalRequest,
            t.RevokeApprovalReply,
            "Revoke an approval you or another person gave, so that it lets nothing start.",
            "launch_and_watch",
            frozenset(("api", "mcp", "cli")),
            None,
            handlers["revoke_approval"],
        ),
        OperationEntry(
            "start",
            "act",
            frozenset(("person", "agent")),
            False,
            ("mc.mission-compose-launch",),
            "Launch gate",
            t.StartRequest,
            t.StartReply,
            "Start a sealed run whose launch is approved; the reply says what let it through.",
            "launch_and_watch",
            frozenset(("api", "mcp", "cli")),
            None,
            handlers["start"],
        ),
        OperationEntry(
            "revoke_principal",
            "act",
            frozenset(("person",)),
            True,
            ("mc.mission-compose-launch",),
            "Launch gate",
            t.RevokePrincipalRequest,
            t.RevokePrincipalReply,
            "Revokes a principal of your tenant; its credentials are refused from the next "
            "request.",
            "people",
            frozenset(("api", "mcp", "cli")),
            None,
            handlers["revoke_principal"],
        ),
    )
