"""Start, choose and compare fork lines for the control handlers.

ForkGroups reads stored plans through blob custody, records fork actions through
ForkGroupRows, and starts or wakes work through the run starter and Wake.
"""

import json

from mission_control.application.control.receipt_refusals import refusal_for
from mission_control.application.engine.fork_groups import (
    CompareLines,
    ForkGroupRows,
    ForkStart,
    LineChoice,
)
from mission_control.application.engine.fork_plans import ForkReply
from mission_control.application.ports.blob_custody_port import BlobBytes, BlobLost
from mission_control.application.ports.run_starter_port import RunStarterPort, Wake
from mission_control.application.refusals import RefusalFactory
from mission_control.domain.engine.canonical_json import hash_bytes
from mission_control.domain.engine.unit_wire import RunInput
from mission_control.domain.surface.edge_types import CallContext, Refusal


class ForkGroups:
    """Start the approved lines of a fork, choose the line to continue, or compare two lines.

    Starting and choosing are confirmed by a person on the page with a passkey,
    which the edge checks (`needs`) before these run.

    Used by: ControlHandlers.
    Calls: ForkGroupRows, BlobBytes, RunStarterPort and Wake.
    Spec: 15 (forks).
    """

    def __init__(
        self,
        rows: ForkGroupRows,
        custody: BlobBytes,
        starter: RunStarterPort,
        wake: Wake,
        refusals: RefusalFactory,
    ) -> None:
        """Bind the collaborators for fork operations.

        Args:
            rows: Read and write fork groups through the run ledger.
            custody: Read an approved plan by its digest.
            starter: Start each reserved destination.
            wake: Wake the waiting work of the selected destination.
            refusals: Make the refusals of what the desk or the ledger finds.
        """
        self.rows = rows
        self.custody = custody
        self.starter = starter
        self.wake = wake
        self.refusals = refusals

    def _plan_unavailable(self) -> Refusal:
        return self.refusals.make(
            "TARGET_UNAVAILABLE", why="No fork plan of that hash is in custody for your tenant."
        )

    async def start(self, call: CallContext, request: ForkStart) -> ForkReply | Refusal:
        """Start the approved destinations of a stored fork.

        Args:
            call: Verified caller and scope.
            request: Stored plan reference, hash and approved destinations.

        Returns:
            The contract's receipt of the started lines, or the refusal of what was found.
        """
        destinations = request.destinations
        count = len(destinations)
        if (
            len({destination.run_id for destination in destinations}) != count
            or len({destination.name for destination in destinations}) != count
        ):
            return self.refusals.make(
                "ACT_INVALID",
                reason="destinations",
                why="Each destination names its own run and its own line.",
            )
        try:
            plan_bytes = await self.custody.get(call.tenant, request.plan_hash)
            plan = json.loads(plan_bytes)
            address = plan["source"]["address"]
            if hash_bytes(plan_bytes) != request.plan_hash or not isinstance(address, str):
                return self._plan_unavailable()
        except (BlobLost, KeyError, ValueError, TypeError):
            return self._plan_unavailable()
        result = await self.rows.start_fork(call, request, plan_bytes.decode(), address)
        refused = refusal_for(result, self.refusals)
        if refused is not None:
            return refused
        if result and result["state"] == "started":
            for destination in destinations:
                await self.starter.start(
                    RunInput(
                        run_id=destination.run_id,
                        tenant=call.tenant,
                        application=call.application,
                        prefix="",
                    )
                )
        return ForkReply(result or {})

    async def choose(self, call: CallContext, request: LineChoice) -> ForkReply | Refusal:
        """Select a destination and wake its waiting work.

        Args:
            call: Verified caller and scope.
            request: Fork group, destination and displayed generation.

        Returns:
            The contract receipt, or the refusal of what was found.
        """
        result = await self.rows.choose_fork(call, request)
        refused = refusal_for(result, self.refusals)
        if refused is not None:
            return refused
        if result and result["state"] == "selected":
            await self.wake(call.application, request.destination, "")
        return ForkReply(result or {})

    async def compare(self, call: CallContext, request: CompareLines) -> ForkReply | Refusal:
        """Freeze or reopen the comparison of two lines.

        Args:
            call: Verified caller and scope.
            request: Runs and any displayed comparison, judge or revisions.

        Returns:
            The contract receipt, or the refusal of what was found.
        """
        result = await self.rows.compare_fork(call, request)
        return refusal_for(result, self.refusals) or ForkReply(result or {})
