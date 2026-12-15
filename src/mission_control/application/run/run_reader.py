"""Read run projections for RunHandlers through the run ledger and record ports."""

from mission_control.application.control.receipt_refusals import refusal_for
from mission_control.application.engine.run_reads import (
    ListUnitsReply,
    ListUnitsRequest,
    ShowRunReply,
    ShowRunRequest,
)
from mission_control.application.engine.task_rounds import PacketReply, PacketRequest
from mission_control.application.launch.launch_rows import scope_of
from mission_control.application.ports.blob_custody_port import BlobScope
from mission_control.application.ports.run_reads_port import RunReadsPort
from mission_control.application.ports.session_recorder_port import SessionRecorderPort
from mission_control.application.record.record_stream import (
    FeedRequest,
    RecordReply,
    SubscriptionRequest,
    describe_page,
    read_prefix,
    selection,
)
from mission_control.application.refusals import RefusalFactory
from mission_control.application.run.run_surface import RUN_SPEND, RUN_SUBSCRIPTION
from mission_control.domain.record.entry_address import parse_read_address
from mission_control.domain.surface.edge_types import CallContext, Refusal


class RunReader:
    """Read one run's overview, units, change feed and frozen review packets."""

    def __init__(
        self, rows: RunReadsPort, record: SessionRecorderPort, refusals: RefusalFactory
    ) -> None:
        self.rows = rows
        self.record = record
        self.refusals = refusals

    async def show_run(self, call: CallContext, request: ShowRunRequest) -> ShowRunReply | Refusal:
        """Read a run overview, or return RUN_NOT_FOUND for an invisible run.

        Args:
            call: Verified caller and tenant scope.
            request: Run to read.
        """
        overview = await self.rows.show_run(scope_of(call), request.run_id)
        return overview or self.refusals.make("RUN_NOT_FOUND")

    async def list_units(
        self, call: CallContext, request: ListUnitsRequest
    ) -> ListUnitsReply | Refusal:
        """Read the requested page of units for a visible run.

        Args:
            call: Verified caller and tenant scope.
            request: Run, filter and page bounds.
        """
        page = await self.rows.list_units(scope_of(call), request)
        return page or self.refusals.make("RUN_NOT_FOUND")

    async def read_feed(self, call: CallContext, request: FeedRequest) -> RecordReply | Refusal:
        """Read a snapshot or resume the record feed from its cursor.

        Args:
            call: Verified tenant scope and record reader.
            request: Run, subtree, cursor and change limit.
        """
        prefix = parse_read_address(request.prefix)
        if prefix is None or prefix.entry is not None:  # the edge holds `limit` to 1 to 100
            reason = "grammar" if prefix is None else "entry_address"
            return self.refusals.make("ADDRESS_INVALID", reason=reason, where="/prefix")
        receipt = await self.record.run_feed(
            BlobScope(call.tenant, call.application),
            request.run_id,
            call.record_reader,
            request.prefix,
            request.cursor,
            request.limit,
        )
        # `narrow_prefix` and `unknown_cursor` are the feed's protocol, not failures: replies.
        return refusal_for(receipt, self.refusals) or RecordReply(receipt=receipt)

    async def read_subscription(
        self, call: CallContext, request: SubscriptionRequest
    ) -> RecordReply | Refusal:
        """Use one authorized fold for the live and recovery transports.

        Args:
            call: Verified reader and tenant.
            request: Projection selection and optional fixed upper bound.
        """
        prefix = read_prefix(request.path)
        if prefix is None:
            return self.refusals.make("ADDRESS_INVALID", reason="grammar", where="/path")
        view = selection(call, request)
        if view is None:
            return RecordReply(receipt={"state": "unsupported"})
        submitter = call.actor_chain[-1].kind == "agent"
        if submitter:
            # Never borrow the represented person's record rights. The store matches this
            # operation against both the current principal and the original seal.
            if not call.authority_reader.allows(RUN_SUBSCRIPTION.name):
                return self.refusals.make("TARGET_UNAVAILABLE")
            view["status_operation"] = RUN_SUBSCRIPTION.name
        else:
            view["budget_operation"] = RUN_SPEND.name
        page = await self.record.subscription_page(
            BlobScope(call.tenant, call.application),
            request.run_id,
            call.record_reader,
            prefix,
            view,
            request.cursor,
            request.through,
            request.start == "history",
            request.limit,
        )
        return refusal_for(page, self.refusals) or RecordReply(
            receipt=describe_page(page, request, submitter=submitter)
        )

    async def read_review_round(
        self, call: CallContext, request: PacketRequest
    ) -> PacketReply | Refusal:
        """Read the output revisions frozen for a review round.

        Args:
            call: Verified reviewer and tenant scope.
            request: Run, checkpoint address and review round.
        """
        packet = await self.rows.task_round(call, request)
        return packet or self.refusals.make("RUN_NOT_FOUND")
