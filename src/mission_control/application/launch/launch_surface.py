"""Launch: turn a composed workflow into a run, with a person's approval in between.

The registry and documentation tools read these six specs and their reply renderers.

The question this domain answers: "What will this run do and cost, and may it start?"

  launch_submit           seal the configuration (held to the lock from workflow_compose) and
                          open an approval; returns the plan's hash and an approval link
  launch_plan             read the launch plan a person will approve, whole or by section
  launch_approval         read an approval's state and the link a person opens
  launch_approve          PERSON ONLY, api + page only, never MCP: yes or no for an exact
                          configuration hash and plan hash
  launch_revoke_approval  person only: take an approval back so that it lets nothing start
  launch_start            record the launch decision, then start the run on Temporal

Agents may submit and start. Only a person approves, and the approve tool never appears on an
agent's tool list: that boundary is in the spec's data (`person_only`, no `mcp` surface), not in
any handler.
"""

from mission_control.domain.launch.launch_types import (
    PLAN_READ_MAX,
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
from mission_control.domain.surface.constraints import POSITIVE_INT32, SHA256_HASH, Length, Range
from mission_control.domain.surface.edge_types import PrincipalKind, Surface, ToolGroup
from mission_control.domain.surface.operation_spec import (
    Completion,
    Example,
    OperationSpec,
    Paging,
    Rendered,
    Repeat,
    TodayFacts,
)

OWNER = "Launch gate"
LAUNCH_GROUP: ToolGroup = "launch_and_watch"
APPROVAL_SUMMARY = (
    "Show an approval's state, its short code and the link a person opens to answer it."
)
FEATURES = ("mc.mission-compose-launch",)
EVERYWHERE: frozenset[Surface] = frozenset({"api", "cli", "mcp"})
PEOPLE_AND_AGENTS: frozenset[PrincipalKind] = frozenset({"person", "agent"})
SEED = "deployments/workflow-seed/workflows"
RUN = ("run", "run_id")
APPROVAL = ("approval", "approval_id")
PLAN_SECTIONS = (
    "changed",
    "brief",
    "stages",
    "leaves",
    "budget_and_forecast",
    "rules_and_hooks",
    "schedule",
    "hash",
)
# Suggest reading at most two omitted sections to keep the next steps short.
NEXT_SECTIONS_SHOWN = 2
EXAMPLE_RUN = "0b6f2c1e-58a4-4f2b-9d53-0f6f3c1f7a10"
EXAMPLE_APPROVAL = "5d0e7a42-1c3b-4e8f-a6d2-9b1f0c2e3d44"
REASON_CHARS = 2000  # A revocation's reason is prose for the audit record, as a description is.


def render_submit(reply: SubmitReply) -> Rendered:
    """Show what was sealed and how to reach the person’s approval."""
    sections = ", ".join(
        f"{section} {count}" for section, count in reply.plan_lines.items() if count
    )
    lines: tuple[str, ...] = (
        f"run {reply.run_id} (pending)",
        f"approval {reply.approval_id}: {reply.approval_state} · short code {reply.short_code}",
        f"configuration {reply.configuration_hash}",
        f"plan {reply.plan_hash} · {sections}",
    )
    if reply.changed:
        lines += (f"{len(reply.changed)} line(s) changed since the last approved launch",)
    return Rendered(
        headline="Submitted: a person must approve before it can start",
        lines=lines,
        next=(
            f"a person opens {reply.link} and approves",
            f"launch_approval approval_id={reply.approval_id}",
            f"launch_start run_id={reply.run_id}",
        ),
    )


def render_plan(reply: ShowLaunchPlanReply) -> Rendered:
    """Summarize the sections shown and suggest reading omitted sections."""
    lines: tuple[str, ...] = (
        f"configuration {reply.configuration_hash}",
        f"plan {reply.plan_hash}",
    )
    for section in PLAN_SECTIONS:
        rows = getattr(reply, section)
        if rows is not None:
            lines += (f"{section}: {len(rows)} line(s)",)
    for left in reply.left_out:
        lines += (f"left out of {left.section}: {left.lines} line(s)",)
    next_calls = tuple(
        f"launch_plan run_id={reply.run_id} sections={left.section}"
        for left in reply.left_out[:NEXT_SECTIONS_SHOWN]
    )
    return Rendered(
        headline=f"Launch plan of run {reply.run_id} ({reply.size:,} characters shown)",
        lines=lines,
        next=(*next_calls, f"launch_start run_id={reply.run_id}  (once a person approved)"),
    )


def render_approval(reply: ShowApprovalReply) -> Rendered:
    """Show the approval’s current state and the next call when one is available."""
    lines: tuple[str, ...] = (
        f"{reply.kind} · short code {reply.short_code}",
        f"lapses {reply.lapses_at:%Y-%m-%d %H:%M} UTC",
    )
    if reply.answer and reply.answered_at is not None:
        lines += (f"answered {reply.answer} at {reply.answered_at:%Y-%m-%d %H:%M} UTC",)
    next_calls: tuple[str, ...]
    if reply.state == "pending":
        next_calls = (f"a person opens {reply.link} and approves",)
    elif reply.state == "approved" and reply.run_id:
        next_calls = (f"launch_start run_id={reply.run_id}",)
    else:
        next_calls = ()
    return Rendered(
        headline=f"Approval {reply.approval_id}: {reply.state}", lines=lines, next=next_calls
    )


def render_approve(reply: ApproveReply) -> Rendered:
    """Show when a person answered and when the approval lapses."""
    return Rendered(
        headline=f"Approval {reply.approval_id}: {reply.state}",
        lines=(
            f"answered {reply.answered_at:%Y-%m-%d %H:%M} UTC",
            f"lapses {reply.lapses_at:%Y-%m-%d %H:%M} UTC",
        ),
        next=("launch_start run_id=<the run>",) if reply.state == "approved" else (),
    )


def render_revoked(reply: RevokeApprovalReply) -> Rendered:
    """Show when the approval was revoked."""
    return Rendered(
        headline=f"Approval {reply.approval_id}: revoked",
        lines=(f"at {reply.revoked_at:%Y-%m-%d %H:%M} UTC", "it lets nothing start from now on"),
        next=(f"launch_approval approval_id={reply.approval_id}",),
    )


def render_start(reply: StartReply) -> Rendered:
    """Show the recorded launch decision and the engine’s response."""
    headline = "Run already active" if reply.already_active else "Run started"
    return Rendered(
        headline=headline,
        lines=(
            f"run {reply.run_id}",
            f"decision {reply.decision_kind} ({reply.decision_id}) by {reply.sponsor}",
            f"engine: {reply.workflow}",
        ),
        next=(f"run_show run_id={reply.run_id}", f"run_feed run_id={reply.run_id}"),
    )


LAUNCH_SUBMIT = OperationSpec(
    name="launch_submit",
    title="Submit a workflow for launch",
    today="submit",
    mode="act",
    request=SubmitRequest,
    reply=SubmitReply,
    document_field="manifest",
    callers=PEOPLE_AND_AGENTS,
    surfaces=EVERYWHERE,
    summary="Seal a composed workflow with its inputs; returns the plan and an approval link.",
    today_facts=TodayFacts(
        owner=OWNER,
        group=LAUNCH_GROUP,
        summary=(
            "Submit a checked workflow with its inputs for launch. Returns the "
            "launch plan's hash and summary and the pending approval a person must answer."
        ),
    ),
    use_when="After workflow_compose passed; give its workflow_id and lock hash.",
    field_notes={
        "manifest": "The same manifest workflow_compose passed, byte for byte.",
        "workflow_id": "The `workflow_id` workflow_compose returned.",
        "lock_hash": "The lock's hash workflow_compose returned.",
        "inputs": "A value for each input the workflow declares, by name.",
        "record_source": "A finished run whose record the workflow reads; only when it reads one.",
        "memory_enabled": "false to run without the workflow's memory.",
    },
    constraints={
        "lock_hash": (SHA256_HASH,),
    },
    effect="writes",
    refuses=(
        "LOCK_NOT_FOUND",
        "LOCK_REVISION_MISMATCH",
        "CATALOG_MOVED",
        "INPUTS_INVALID",
        "WORLD_UNAVAILABLE",
    ),
    refuses_compile=True,
    render=render_submit,
    resource=("workflow", "workflow_id"),
    stores=(
        "reads.launch_view",
        "reads.check_result_by_lock",
        "reads.lock_by_hash",
        "functions.read_catalog_items",
        "functions.read_record_workspace",
        "reads.last_approved_configuration",
        "functions.previous_workflow_export",
        "functions.record_blob",
        "functions.seal_configuration",
        "internal.create_pending_run",
        "internal.lock_moved",
        "internal.write_audit_row",
    ),
    services=("custody", "provider_table"),
    repeat=Repeat(
        by="request_id",
        returns="The first reply again: the same run, approval and hashes. "
        "Nothing is sealed twice.",
        derives=("run_id", "approval_id"),
    ),
    completion=Completion(
        when="later",
        follow=("launch_approval", "launch_plan"),
        says="The run is sealed and pending. It can start only after a person "
        "approves the plan at the link.",
    ),
    features=("mc.catalog-selection", *FEATURES),
    examples=(
        Example(
            title="Submit delegate-call",
            request={
                "workflow_id": "7c1d5b0a-3e2f-4a61-8b9c-2d4e6f8a0b1c",
                "lock_hash": "sha256:" + "ab12" * 16,
                "inputs": {"question": "What changed in the EU AI Act in 2026?"},
            },
            document=f"{SEED}/delegate-call.yml",
            after=("workflow_compose",),
        ),
    ),
)

LAUNCH_PLAN = OperationSpec(
    name="launch_plan",
    title="Read a launch plan",
    today="show_launch_plan",
    mode="read",
    request=ShowLaunchPlanRequest,
    reply=ShowLaunchPlanReply,
    callers=PEOPLE_AND_AGENTS,
    surfaces=EVERYWHERE,
    summary="Show the launch plan of a sealed run, whole or by section.",
    today_facts=TodayFacts(
        owner=OWNER,
        group=LAUNCH_GROUP,
        summary="Show the launch plan of a sealed run, whole or by section.",
    ),
    use_when="To see what a submitted run will do and cost before a person approves it.",
    field_notes={
        "run_id": "The run launch_submit returned.",
        "sections": "Only these sections; empty means all eight.",
        "max_chars": "Stop adding lines after this many characters.",
    },
    constraints={
        "max_chars": (Range(1, PLAN_READ_MAX),),
    },
    effect="reads",
    bounded_by=("max_chars", "sections"),
    paging=Paging(
        kind="budget",
        today="request `max_chars` (1-32000) and `sections`; reply `size` and "
        "`left_out` (lines cut, per section)",
    ),
    refuses=("RUN_NOT_PENDING",),
    render=render_plan,
    resource=RUN,
    stores=("reads.launch_view",),
    services=("custody",),
    features=FEATURES,
    examples=(
        Example(
            title="Read the stages and the budget",
            request={"run_id": EXAMPLE_RUN, "sections": ["stages", "budget_and_forecast"]},
            after=("launch_submit",),
        ),
        Example(
            "A size above the limit is refused at the edge",
            {"run_id": EXAMPLE_RUN, "max_chars": 500000},
            expect="REQUEST_INVALID",
            offline=True,
        ),
    ),
)

LAUNCH_APPROVAL = OperationSpec(
    name="launch_approval",
    title="Read an approval",
    today="show_approval",
    mode="read",
    request=ShowApprovalRequest,
    reply=ShowApprovalReply,
    callers=PEOPLE_AND_AGENTS,
    surfaces=EVERYWHERE,
    summary=APPROVAL_SUMMARY,
    today_facts=TodayFacts(
        owner=OWNER,
        group=LAUNCH_GROUP,
        summary=APPROVAL_SUMMARY,
    ),
    use_when="After launch_submit, to learn whether the person has answered.",
    field_notes={"approval_id": "The approval launch_submit returned."},
    effect="reads",
    refuses=("APPROVAL_NOT_PENDING",),
    render=render_approval,
    resource=APPROVAL,
    stores=("reads.approval_view",),
    features=FEATURES,
    examples=(
        Example(
            title="Has the person answered?",
            request={"approval_id": EXAMPLE_APPROVAL},
            after=("launch_submit",),
        ),
    ),
)

LAUNCH_APPROVE = OperationSpec(
    name="launch_approve",
    title="Approve a launch",
    today="approve",
    mode="act",
    request=ApproveRequest,
    reply=ApproveReply,
    callers=frozenset({"person"}),
    person_only=True,
    surfaces=frozenset({"api", "page"}),
    signed_on_page=True,
    summary="Answer a pending approval as a person: yes or no, for the hash you were shown.",
    today_facts=TodayFacts(
        owner=OWNER,
        group=None,
        summary="Answer a pending approval as a person: yes or no, for the hash you were shown.",
    ),
    field_notes={
        "approval_id": "The approval to answer.",
        "answer": "yes or no.",
        "configuration_hash": "The configuration hash shown to you.",
        "plan_hash": "The launch plan's hash shown to you.",
        "renderer_version": "The version of the plan renderer that showed it.",
    },
    constraints={
        "configuration_hash": (SHA256_HASH,),
        "plan_hash": (SHA256_HASH,),
        "renderer_version": (POSITIVE_INT32,),
    },
    effect="writes",
    refuses=(
        "APPROVAL_NOT_PENDING",
        "APPROVAL_LAPSED",
        "APPROVAL_REVOKED",
        "CONFIGURATION_MISMATCH",
    ),
    render=render_approve,
    resource=APPROVAL,
    stores=("reads.approval_view", "functions.record_approval", "internal.write_audit_row"),
    repeat=Repeat(
        by="state",
        returns="An answered approval is not pending: the second answer is refused "
        "APPROVAL_NOT_PENDING by the contract function.",
        verified=False,
    ),
    features=("mc.human-review", *FEATURES),
    examples=(
        Example(
            title="A person says yes",
            request={
                "approval_id": EXAMPLE_APPROVAL,
                "answer": "yes",
                "configuration_hash": "sha256:" + "c3d9" * 16,
                "plan_hash": "sha256:" + "71fe" * 16,
                "renderer_version": 1,
            },
            after=("launch_submit",),
        ),
        Example(
            "A hash that is not a hash is refused at the edge",
            {
                "approval_id": EXAMPLE_APPROVAL,
                "answer": "yes",
                "configuration_hash": "c3d9",
                "plan_hash": "sha256:" + "71fe" * 16,
                "renderer_version": 1,
            },
            expect="REQUEST_INVALID",
            offline=True,
        ),
    ),
)

LAUNCH_REVOKE_APPROVAL = OperationSpec(
    name="launch_revoke_approval",
    title="Revoke an approval",
    today="revoke_approval",
    mode="act",
    request=RevokeApprovalRequest,
    reply=RevokeApprovalReply,
    callers=frozenset({"person"}),
    person_only=True,
    surfaces=EVERYWHERE,
    summary="Revoke an approval you or another person gave, so that it lets nothing start.",
    today_facts=TodayFacts(
        owner=OWNER,
        group=LAUNCH_GROUP,
        summary="Revoke an approval you or another person gave, so that it lets nothing start.",
    ),
    field_notes={"approval_id": "The approval to revoke.", "reason": "Why, for the audit record."},
    constraints={
        "reason": (Length(0, REASON_CHARS),),
    },
    effect="destructive",
    refuses=("APPROVAL_NOT_PENDING", "APPROVAL_LAPSED", "APPROVAL_USED"),
    render=render_revoked,
    resource=APPROVAL,
    stores=("functions.revoke_approval", "internal.write_audit_row"),
    repeat=Repeat(
        by="state",
        returns="The contract function decides; a revoked approval stays revoked.",
        verified=False,
    ),
    features=("mc.human-review", *FEATURES),
)

LAUNCH_START = OperationSpec(
    name="launch_start",
    title="Start an approved run",
    today="start",
    mode="act",
    request=StartRequest,
    reply=StartReply,
    callers=PEOPLE_AND_AGENTS,
    surfaces=EVERYWHERE,
    summary="Start a sealed run whose launch is approved; the reply says what let it through.",
    today_facts=TodayFacts(
        owner=OWNER,
        group=LAUNCH_GROUP,
        summary="Start a sealed run whose launch is approved; the reply says what let it through.",
    ),
    field_notes={"run_id": "The sealed run launch_submit returned."},
    effect="starts_work",
    refuses=(
        "RUN_NOT_PENDING",
        "APPROVAL_REQUIRED",
        "APPROVAL_LAPSED",
        "APPROVAL_REVOKED",
        "APPROVAL_USED",
        "CONFIGURATION_MISMATCH",
        "SPONSOR_POLICY_REQUIRED",
    ),
    render=render_start,
    resource=RUN,
    stores=(
        "reads.launch_view",
        "functions.start_run",
        "internal.decide_launch",
        "internal.write_audit_row",
    ),
    services=("temporal",),
    repeat=Repeat(
        by="state",
        returns="The same decision with `already_active: true`, and the engine "
        "answers `already_started`. The run is not started twice.",
        derives=("decision_id",),
    ),
    completion=Completion(
        when="later",
        follow=("run_show", "run_feed"),
        says="The reply means the launch decision is recorded and the engine has the "
        "run. The work happens afterwards.",
    ),
    features=FEATURES,
    examples=(
        Example(
            title="Start after approval", request={"run_id": EXAMPLE_RUN}, after=("launch_approve",)
        ),
    ),
)

SPECS = (
    LAUNCH_SUBMIT,
    LAUNCH_PLAN,
    LAUNCH_APPROVAL,
    LAUNCH_APPROVE,
    LAUNCH_REVOKE_APPROVAL,
    LAUNCH_START,
)
