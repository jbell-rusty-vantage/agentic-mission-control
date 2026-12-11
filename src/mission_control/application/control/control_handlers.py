"""Bind control specs to the API's command, run and review services."""

from mission_control.application.control.control_surface import SPECS
from mission_control.application.control.review_desk import ReviewDesk
from mission_control.application.control.run_control import RunControl
from mission_control.application.engine.output_edits import EditReply, EditRequest, OutputEdits
from mission_control.application.engine.review_inputs import ControlPreview, EditCandidate
from mission_control.application.engine.run_reads import (
    ExtendLimitRequest,
    LimitReply,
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
    ) -> None:
        self.commands = commands
        self.runs = runs
        self.answers = answers
        self.reviews = reviews
        self.edits = edits

    async def control_command(self, call: CallContext, request: Command) -> CommandReply:
        """Submit a command to a run or unit.

        Args:
            call: Verified caller and scope.
            request: Command target, kind and payload.
        """
        return await self.commands.accept(call, request)

    async def control_command_show(self, call: CallContext, request: CommandLookup) -> CommandReply:
        """Read the receipt of a command.

        Args:
            call: Verified caller and scope.
            request: Run, sender and command ID.
        """
        return await self.commands.read_command(call, request)

    async def control_add_context(self, call: CallContext, request: ContextFile) -> CommandReply:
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

    async def control_extend_limit(
        self, call: CallContext, request: ExtendLimitRequest
    ) -> LimitReply:
        """Raise a held container limit.

        Args:
            call: Verified caller and scope.
            request: Run, container, displayed position and new limit.
        """
        return await self.runs.extend_limit(call, request)

    async def control_budget(self, call: CallContext, request: MoneyPolicy) -> CommandReply:
        """Set the caller’s budget policy.

        Args:
            call: Verified caller and scope.
            request: Displayed policy version, ceiling and price.
        """
        return await self.commands.configure_policy(call, request)

    async def control_answer(self, call: CallContext, request: ChoiceRequest) -> ChoiceReply:
        """Answer a stage decision.

        Args:
            call: Verified caller and scope.
            request: Decision reference, version and choice.
        """
        return await self.answers.apply_request_answer(call, request)

    async def control_review_resolve(
        self, call: CallContext, request: ReviewDecision
    ) -> ReviewReply:
        """Resolve a checkpoint review.

        Args:
            call: Verified caller and scope.
            request: Displayed packet and signed decision.
        """
        return await self.reviews.resolve(call, request)

    async def control_review_edit(self, call: CallContext, request: EditCandidate) -> EditReply:
        """Prepare replacement bytes for a review.

        Args:
            call: Verified caller and scope.
            request: Displayed revision and replacement bytes.
        """
        return await self.reviews.prepare_edit(call, request)

    async def control_review_preview(self, call: CallContext, request: ControlPreview) -> EditReply:
        """Preview the effect of a review control.

        Args:
            call: Verified caller and scope.
            request: Checkpoint and proposed action.
        """
        return await self.reviews.preview(call, request)

    async def control_edit_output(self, call: CallContext, request: EditRequest) -> EditReply:
        """Confirm the approved replacement of an output.

        Args:
            call: Verified caller and scope.
            request: Approved edit, displayed revision and bytes.
        """
        return await self.edits.confirm(call, request)


COMMANDS = "mission_control.application.engine.steering:CommandDesk."
RUNS = "mission_control.application.control.run_control:RunControl."
ANSWERS = "mission_control.application.record.entry_reads:EntryReads."
REVIEWS = "mission_control.application.control.review_desk:ReviewDesk."
EDITS = "mission_control.application.engine.output_edits:OutputEdits."

DOMAIN = Domain(
    name="control",
    title="Control: steer a running run",
    question="How do I steer, stop or review a running run?",
    specs=SPECS,
    handlers=ControlHandlers,
    services={
        "control_command": COMMANDS + "accept",
        "control_command_show": COMMANDS + "read_command",
        "control_add_context": COMMANDS + "register_file",
        "control_stop": RUNS + "stop",
        "control_extend_limit": RUNS + "extend_limit",
        "control_budget": COMMANDS + "configure_policy",
        "control_answer": ANSWERS + "apply_request_answer",
        "control_review_resolve": REVIEWS + "resolve",
        "control_review_edit": REVIEWS + "prepare_edit",
        "control_review_preview": REVIEWS + "preview",
        "control_edit_output": EDITS + "confirm",
    },
)
