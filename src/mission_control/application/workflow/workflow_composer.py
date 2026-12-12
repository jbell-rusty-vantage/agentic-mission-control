"""WorkflowComposer: compose a workflow manifest without launching it; and the next steps it gives.

Called by WorkflowHandlers (workflow_compose). Calls validate_manifest (pure, no catalog),
fit_validate_result (cut its findings to 8,000 characters), DraftCompiler.check_draft (compile and
record findings) and fit_check_reply (cut the check to 8,000 characters). Holds the stand-in
derive_workflow_id (21's naming of a workflow).
"""

from uuid import UUID, uuid5

from mission_control.application.launch.launch_surface import (
    LAUNCH_APPROVE,
    LAUNCH_START,
    LAUNCH_SUBMIT,
)
from mission_control.application.workflow.check_reply import (
    REPLY_CHARS,
    fit_check_reply,
    fit_validate_result,
)
from mission_control.application.workflow.draft_compiler import DraftCompiler
from mission_control.application.workflow.workflow_surface import (
    WORKFLOW_COMPOSE,
    WORKFLOW_VALIDATE,
    CheckReply,
    ComposeReply,
)
from mission_control.domain.engine.compiler.authoring_requests import validate_manifest
from mission_control.domain.engine.compiler.compiler import Compiler
from mission_control.domain.launch.launch_types import WorkflowId
from mission_control.domain.surface.edge_types import CallContext


def derive_workflow_id(call: CallContext) -> WorkflowId:
    """The workflow id of a first draft: derived from the request id, so a repeat lands on it.

    A stand-in for 21's naming of a workflow before its first check (tools/quality/stand-ins.toml).
    """
    return WorkflowId(uuid5(call.tenant, call.request_id))


def next_steps(outcome: str, reply: CheckReply | None, cut: int = 0) -> tuple[str, ...]:
    """What to do after a compose, naming the operations from their specs.

    This is the one source of a compose's next steps: the reply carries them and
    `render_compose` shows them, so the text and the envelope never differ. A call the author
    can make as it stands is written `<operation> field=value ...`, which `next_line_for` shows
    as a `missionctl` command on the CLI. `cut` counts the validation findings shortened or left
    out to fit the reply; then the first step says where to read them whole."""
    whole = (
        (
            f"{cut} validation finding(s) were shortened or left out to keep the reply within "
            f"{REPLY_CHARS:,} characters; {WORKFLOW_VALIDATE.name} returns them whole.",
        )
        if cut
        else ()
    )
    return (*whole, *_steps_after(outcome, reply))


def _steps_after(outcome: str, reply: CheckReply | None) -> tuple[str, ...]:
    """The next steps for a compose's outcome."""
    compose = WORKFLOW_COMPOSE.name
    if outcome == "refused":
        return (
            "Fix each refusal at its line (where, line, remedy.edit when given), then "
            f"{compose} again.",
        )
    if outcome == "open":
        return (f"Answer each open item at its line, then {compose} again.",)
    assert reply is not None and reply.lock is not None
    return (
        f"{LAUNCH_SUBMIT.name} workflow_id={reply.workflow_id} lock_hash={reply.lock['hash']} "
        "inputs=<json> <same manifest>",
        f"Then a person answers with {LAUNCH_APPROVE.name}, and {LAUNCH_START.name} starts it.",
        "Not launching is fine: this composition is recorded as check_result "
        f"{reply.check_result} and needs nothing more.",
    )


class WorkflowComposer:
    """Check a workflow manifest offline and against the catalog, then suggest next steps.

    Composing never seals, submits or starts anything. A passing compose records a check result
    and returns the lock (every ref the manifest names, resolved to an exact version) that
    launch_submit needs.

    Used by: WorkflowHandlers.workflow_compose.
    Calls:   validate_manifest (pure), fit_validate_result, DraftCompiler.check_draft,
             fit_check_reply, next_steps.
    Spec:    03 §12.2, §14.2.
    """

    def __init__(self, *, compiler: Compiler, drafts: DraftCompiler) -> None:
        self.compiler = compiler
        self.drafts = drafts

    async def compose(
        self, call: CallContext, manifest: bytes, workflow_id: UUID | None
    ) -> ComposeReply:
        """Validate a manifest offline before checking it against the catalog.

        Args:
            call: the verified caller; the catalog is read as this caller may see it.
            manifest: the workflow manifest's YAML bytes.
            workflow_id: the workflow this draft revises; when absent, one is derived from the
                request id, so repeating the call gives the same id.

        Returns:
            The offline findings, the catalog check when it ran, and the next steps.

        Raises:
            WorldUnavailable: the catalog or a provider table could not be read at one
                generation. The workflow domain maps it; sending the same call again is safe.
        """
        offline = fit_validate_result(validate_manifest(self.compiler, manifest))
        if offline.result.refusals:
            return ComposeReply(
                outcome="refused",
                launched=False,
                validate=offline.result,
                check=None,
                next=next_steps("refused", None, offline.cut),
            )
        checked = await self.check(call, manifest, workflow_id)
        outcome = str(checked.outcome)
        return ComposeReply(
            outcome=outcome,
            launched=False,
            validate=offline.result,
            check=checked,
            next=next_steps(outcome, checked, offline.cut),
        )

    async def check(
        self, call: CallContext, manifest: bytes, workflow_id: UUID | None
    ) -> CheckReply:
        """Compile a draft against the catalog the caller can see, record it, and cut the reply."""
        chosen = WorkflowId(workflow_id) if workflow_id else derive_workflow_id(call)
        result = await self.drafts.check_draft(call, manifest, chosen)
        return fit_check_reply(result)
