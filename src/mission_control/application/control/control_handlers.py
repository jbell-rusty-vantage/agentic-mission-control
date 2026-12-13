"""Bind control specs for the API and registry publisher.

ControlHandlers forwards verified calls to the command, run, review, fork and
workspace services that carry out each operation.
"""

from mission_control.application.control.control_surface import SPECS
from mission_control.application.control.forks import ForkGroups
from mission_control.application.control.review_desk import ReviewDesk
from mission_control.application.control.run_control import RunControl
from mission_control.application.engine.fork_groups import CompareLines, ForkStart, LineChoice
from mission_control.application.engine.fork_plans import ForkPlans, ForkReply, ForkRequest
from mission_control.application.engine.output_edits import EditReply, EditRequest, OutputEdits
from mission_control.application.engine.review_inputs import ControlPreview, EditCandidate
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
from mission_control.application.engine.steering import (
    Command,
    CommandDesk,
    CommandLookup,
    CommandReply,
    ContextFile,
    MoneyPolicy,
)
from mission_control.application.engine.task_rounds import ReviewDecision, ReviewReply
from mission_control.application.people.page_acts import PersonReply
from mission_control.application.people.takeover import (
    Takeover,
    TakeoverDesk,
    TakeoverReturn,
    Workspace,
)
from mission_control.application.record.entry_reads import ChoiceReply, ChoiceRequest, EntryReads
from mission_control.domain.surface.edge_types import CallContext, Refusal
from mission_control.domain.surface.operation_spec import Domain


class ControlHandlers:
    """Dispatch each operation to the service that owns it."""

    def __init__(
        self,
        commands: CommandDesk,
        runs: RunControl,
        answers: EntryReads,
        reviews: ReviewDesk,
        edits: OutputEdits,
        plans: ForkPlans,
        forks: ForkGroups,
        takeover: TakeoverDesk,
    ) -> None:
        """Bind the services provided by the API process.

        Args:
            commands: Accept commands and read their receipts.
            runs: Stop runs and extend held limits.
            answers: Apply answers to stage decisions.
            reviews: Resolve checkpoint reviews and prepare review inputs.
            edits: Confirm replacements for reviewed outputs.
            plans: Preview continuations from a visible checkpoint.
            forks: Start, choose and compare fork lines.
            takeover: Manage transfers of paused workspaces.
        """
        self.commands = commands
        self.runs = runs
        self.answers = answers
        self.reviews = reviews
        self.edits = edits
        self.plans = plans
        self.forks = forks
        self.takeover = takeover

    async def control_command(self, call: CallContext, request: Command) -> CommandReply | Refusal:
        """Submit a command to a run or unit.

        Args:
            call: Verified caller and scope.
            request: Command target, kind and payload.
        """
        return await self.commands.accept(call, request)

    async def control_command_show(
        self, call: CallContext, request: CommandLookup
    ) -> CommandReply | Refusal:
        """Read the receipt of a command.

        Args:
            call: Verified caller and scope.
            request: Run, sender and command ID.
        """
        return await self.commands.read_command(call, request)

    async def control_add_context(
        self, call: CallContext, request: ContextFile
    ) -> CommandReply | Refusal:
        """Attach immutable bytes to one unit generation.

        Args:
            call: Verified caller and scope.
            request: Unit target, file reference and bytes.
        """
        return await self.commands.register_file(call, request)

    async def control_stop(
        self, call: CallContext, request: ShowRunRequest
    ) -> StopRunReply | Refusal:
        """Request a durable run stop.

        Args:
            call: Verified caller and scope.
            request: Run to stop.
        """
        return await self.runs.stop(call, request)

    async def control_probe_effect(
        self, call: CallContext, request: ProbeEffectRequest
    ) -> ProbeEffectReply | Refusal:
        """Check the original effect key without repeating its dispatch.

        Args:
            call: Verified caller and scope.
            request: Run, stage, uncertain attempt and displayed position.
        """
        return await self.runs.probe_effect(call, request)

    async def control_retry_agent(
        self, call: CallContext, request: RetryAgentRequest
    ) -> RetryAgentReply | Refusal:
        """Ask for a fresh isolated attempt after a recorded fault.

        Args:
            call: Verified caller and scope.
            request: Run, stage, faulted attempt and displayed position.
        """
        return await self.runs.retry_agent(call, request)

    async def control_extend_limit(
        self, call: CallContext, request: ExtendLimitRequest
    ) -> LimitReply | Refusal:
        """Raise a held container limit.

        Args:
            call: Verified caller and scope.
            request: Run, container, displayed position and new limit.
        """
        return await self.runs.extend_limit(call, request)

    async def control_budget(
        self, call: CallContext, request: MoneyPolicy
    ) -> CommandReply | Refusal:
        """Set the caller’s budget policy.

        Args:
            call: Verified caller and scope.
            request: Displayed policy version, ceiling and price.
        """
        return await self.commands.configure_policy(call, request)

    async def control_answer(
        self, call: CallContext, request: ChoiceRequest
    ) -> ChoiceReply | Refusal:
        """Answer a stage decision.

        Args:
            call: Verified caller and scope.
            request: Decision reference, version and choice.
        """
        return await self.answers.apply_request_answer(call, request)

    async def control_review_resolve(
        self, call: CallContext, request: ReviewDecision
    ) -> ReviewReply | Refusal:
        """Resolve a checkpoint review.

        Args:
            call: Verified caller and scope.
            request: Displayed packet and signed decision.
        """
        return await self.reviews.resolve(call, request)

    async def control_review_edit(
        self, call: CallContext, request: EditCandidate
    ) -> EditReply | Refusal:
        """Prepare replacement bytes for a review.

        Args:
            call: Verified caller and scope.
            request: Displayed revision and replacement bytes.
        """
        return await self.reviews.prepare_edit(call, request)

    async def control_review_preview(
        self, call: CallContext, request: ControlPreview
    ) -> EditReply | Refusal:
        """Preview the effect of a review control.

        Args:
            call: Verified caller and scope.
            request: Checkpoint and proposed action.
        """
        return await self.reviews.preview(call, request)

    async def control_edit_output(
        self, call: CallContext, request: EditRequest
    ) -> EditReply | Refusal:
        """Confirm the approved replacement of an output.

        Args:
            call: Verified caller and scope.
            request: Approved edit, displayed revision and bytes.
        """
        return await self.edits.confirm(call, request)

    async def control_fork_prepare(
        self, call: CallContext, request: ForkRequest
    ) -> ForkReply | Refusal:
        """Prepare continuations from a visible checkpoint.

        Args:
            call: Verified caller and scope.
            request: Source point and proposed variants.
        """
        return await self.plans.preview(call, request)

    async def control_fork_compare(
        self, call: CallContext, request: CompareLines
    ) -> ForkReply | Refusal:
        """Freeze or reopen a comparison of two fork lines.

        Args:
            call: Verified caller and scope.
            request: Runs and any comparison or output revisions.
        """
        return await self.forks.compare(call, request)

    async def control_fork_choose(
        self, call: CallContext, request: LineChoice
    ) -> ForkReply | Refusal:
        """Select a fork line and wake its waiting work.

        Args:
            call: Verified caller and scope.
            request: Fork group, destination and displayed generation.
        """
        return await self.forks.choose(call, request)

    async def control_fork_start(
        self, call: CallContext, request: ForkStart
    ) -> ForkReply | Refusal:
        """Start the approved destinations of a prepared fork.

        Args:
            call: Verified caller and scope.
            request: Stored plan reference, hash and approved destinations.
        """
        return await self.forks.start(call, request)

    async def control_takeover_begin(
        self, call: CallContext, request: Takeover
    ) -> PersonReply | Refusal:
        """Acquire the paused workspace and fence its previous capability.

        Args:
            call: Verified caller and scope.
            request: Workspace, expected epoch and matching pause.
        """
        return await self.takeover.begin(call, request)

    async def control_takeover_show(
        self, call: CallContext, request: Workspace
    ) -> PersonReply | Refusal:
        """Read the workspace capability epoch and transfer receipt.

        Args:
            call: Verified caller and scope.
            request: Unit target and workspace sandbox.
        """
        return await self.takeover.inspect(call, request)

    async def control_takeover_return(
        self, call: CallContext, request: TakeoverReturn
    ) -> PersonReply | Refusal:
        """Return the selected file and resume the workspace.

        Args:
            call: Verified caller and scope.
            request: Workspace, handoff, expected epoch and selected file.
        """
        return await self.takeover.finish(call, request)


COMMANDS = "mission_control.application.engine.steering:CommandDesk."
RUNS = "mission_control.application.control.run_control:RunControl."
ANSWERS = "mission_control.application.record.entry_reads:EntryReads."
REVIEWS = "mission_control.application.control.review_desk:ReviewDesk."
EDITS = "mission_control.application.engine.output_edits:OutputEdits."

PLANS = "mission_control.application.engine.fork_plans:ForkPlans."
FORKS = "mission_control.application.control.forks:ForkGroups."
TAKEOVER = "mission_control.application.people.takeover:TakeoverDesk."

DOMAIN = Domain(
    name="control",
    title="Control: steer a running run",
    question="How do I steer, stop, fork or review a run, or take over a paused workspace?",
    specs=SPECS,
    handlers=ControlHandlers,
    services={
        "control_command": COMMANDS + "accept",
        "control_command_show": COMMANDS + "read_command",
        "control_add_context": COMMANDS + "register_file",
        "control_stop": RUNS + "stop",
        "control_probe_effect": RUNS + "probe_effect",
        "control_retry_agent": RUNS + "retry_agent",
        "control_extend_limit": RUNS + "extend_limit",
        "control_budget": COMMANDS + "configure_policy",
        "control_answer": ANSWERS + "apply_request_answer",
        "control_review_resolve": REVIEWS + "resolve",
        "control_review_edit": REVIEWS + "prepare_edit",
        "control_review_preview": REVIEWS + "preview",
        "control_edit_output": EDITS + "confirm",
        "control_fork_prepare": PLANS + "preview",
        "control_fork_compare": FORKS + "compare",
        "control_fork_choose": FORKS + "choose",
        "control_fork_start": FORKS + "start",
        "control_takeover_begin": TAKEOVER + "begin",
        "control_takeover_show": TAKEOVER + "inspect",
        "control_takeover_return": TAKEOVER + "finish",
    },
)
