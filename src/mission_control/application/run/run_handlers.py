"""Bind the run reads to RunReader, the record service and the command desk."""

from mission_control.application.engine.run_reads import (
    ListUnitsReply,
    ListUnitsRequest,
    ShowRunReply,
    ShowRunRequest,
)
from mission_control.application.engine.steering import CommandDesk, CommandReply, MoneyLookup
from mission_control.application.engine.task_rounds import PacketReply, PacketRequest
from mission_control.application.record.entry_reads import (
    ChoiceReply,
    EntryReads,
    ListEntriesReply,
    ListEntriesRequest,
    OpenReply,
    OpenRequest,
    OutputBodyReply,
    OutputBodyRequest,
    RevisionReply,
    RevisionRequest,
    StageHoldRequest,
)
from mission_control.application.record.record_stream import (
    FeedRequest,
    RecordReply,
    SubscriptionRequest,
)
from mission_control.application.run.run_reader import RunReader
from mission_control.application.run.run_surface import SPECS
from mission_control.domain.surface.edge_types import CallContext, Refusal
from mission_control.domain.surface.operation_spec import Domain


class RunHandlers:
    """Serve the run specs using the API process's read services."""

    def __init__(self, reader: RunReader, entries: EntryReads, commands: CommandDesk) -> None:
        self.reader = reader
        self.entries = entries
        self.commands = commands

    async def run_show(self, call: CallContext, request: ShowRunRequest) -> ShowRunReply | Refusal:
        """Show a run overview.

        Args:
            call: Verified caller and scope.
            request: Run to inspect.
        """
        return await self.reader.show_run(call, request)

    async def run_units(
        self, call: CallContext, request: ListUnitsRequest
    ) -> ListUnitsReply | Refusal:
        """List a page of units.

        Args:
            call: Verified caller and scope.
            request: Run, filter and page bounds.
        """
        return await self.reader.list_units(call, request)

    async def run_feed(self, call: CallContext, request: FeedRequest) -> RecordReply | Refusal:
        """Read a snapshot or changes in a run record.

        Args:
            call: Verified caller and scope.
            request: Run, subtree, cursor and change limit.
        """
        return await self.reader.read_feed(call, request)

    async def run_subscription(
        self, call: CallContext, request: SubscriptionRequest
    ) -> RecordReply | Refusal:
        """Read one negotiated snapshot or change page.

        Args:
            call: Verified person and tenant.
            request: Run and projection selection.
        """
        return await self.reader.read_subscription(call, request)

    async def run_entries(
        self, call: CallContext, request: ListEntriesRequest
    ) -> ListEntriesReply | Refusal:
        """List the record entries of a run.

        Args:
            call: Verified caller and scope.
            request: Run, prefix and page bounds.
        """
        return await self.entries.list_entries(call, request)

    async def run_entry(self, call: CallContext, request: OpenRequest) -> OpenReply | Refusal:
        """Open a slice of a record entry.

        Args:
            call: Verified caller and scope.
            request: Run, entry address and slice bounds.
        """
        return await self.entries.open_body(call, request)

    async def run_output(self, call: CallContext, request: RevisionRequest) -> RevisionReply:
        """Read the recorded facts of an output revision.

        Args:
            call: Verified caller and scope.
            request: Run and output revision.
        """
        return await self.entries.read_output_revision(call, request)

    async def run_output_body(
        self, call: CallContext, request: OutputBodyRequest
    ) -> OutputBodyReply | Refusal:
        """Open a slice of an output revision.

        Args:
            call: Verified caller and scope.
            request: Output revision and byte range.
        """
        return await self.entries.read_output_body(call, request)

    async def run_hold(self, call: CallContext, request: StageHoldRequest) -> ChoiceReply | Refusal:
        """Read the decision assigned to a stage reviewer.

        Args:
            call: Verified caller and scope.
            request: Run, held stage and attempt.
        """
        return await self.entries.read_stage_hold(call, request)

    async def run_round(self, call: CallContext, request: PacketRequest) -> PacketReply | Refusal:
        """Read the revisions frozen for a review round.

        Args:
            call: Verified caller and scope.
            request: Run, checkpoint and round.
        """
        return await self.reader.read_review_round(call, request)

    async def run_spend(self, call: CallContext, request: MoneyLookup) -> CommandReply | Refusal:
        """Read budget and priced usage for a run.

        Args:
            call: Verified caller and scope.
            request: Run and posting positions.
        """
        return await self.commands.money_account(call, request)


READER = "mission_control.application.run.run_reader:RunReader."
ENTRIES = "mission_control.application.record.entry_reads:EntryReads."
COMMANDS = "mission_control.application.engine.steering:CommandDesk."

DOMAIN = Domain(
    name="run",
    title="Run: inspect a run (reads only)",
    question="What is this run doing, and what has it produced?",
    specs=SPECS,
    handlers=RunHandlers,
    services={
        "run_show": READER + "show_run",
        "run_units": READER + "list_units",
        "run_feed": READER + "read_feed",
        "run_subscription": READER + "read_subscription",
        "run_entries": ENTRIES + "list_entries",
        "run_entry": ENTRIES + "open_body",
        "run_output": ENTRIES + "read_output_revision",
        "run_output_body": ENTRIES + "read_output_body",
        "run_hold": ENTRIES + "read_stage_hold",
        "run_round": READER + "read_review_round",
        "run_spend": COMMANDS + "money_account",
    },
)
