"""Start, choose and compare fork lines for the control handlers.

ForkGroups reads stored plans through blob custody, records fork actions through
ForkGroupRows, and starts or wakes work through the run starter and Wake.
"""

import json

from mission_control.application.engine.fork_groups import (
    CompareLines,
    ForkGroupRows,
    ForkStart,
    LineChoice,
)
from mission_control.application.engine.fork_plans import ForkReply
from mission_control.application.ports.blob_custody_port import BlobBytes, BlobLost
from mission_control.application.ports.run_starter_port import RunStarterPort, Wake
from mission_control.domain.engine.canonical_json import hash_bytes
from mission_control.domain.engine.unit_wire import RunInput
from mission_control.domain.surface.edge_types import CallContext

# The fork contract allows no more than sixteen destinations in one reservation.
MAX_DESTINATIONS = 16


def _signed_on_page(call: CallContext) -> bool:
    return call.transport == "page" and all(
        isinstance(call.authority.get(key), str) for key in ("passkey", "act")
    )


class ForkGroups:
    """Start the approved lines of a fork, choose the line to continue, or compare two lines.

    Starting and choosing require a passkey-signed person-page act. Calls
    without one receive the receipt state `unavailable`.

    Used by: ControlHandlers.
    Calls: ForkGroupRows, BlobBytes, RunStarterPort and Wake.
    Spec: 15 (forks).
    """

    def __init__(
        self, rows: ForkGroupRows, custody: BlobBytes, starter: RunStarterPort, wake: Wake
    ) -> None:
        """Bind the collaborators for fork operations.

        Args:
            rows: Read and write fork groups through the run ledger.
            custody: Read an approved plan by its digest.
            starter: Start each reserved destination.
            wake: Wake the waiting work of the selected destination.
        """
        self.rows = rows
        self.custody = custody
        self.starter = starter
        self.wake = wake

    async def start(self, call: CallContext, request: ForkStart) -> ForkReply:
        """Start the approved destinations of a stored fork.

        Args:
            call: Verified caller and scope.
            request: Stored plan reference, hash and approved destinations.

        Returns:
            The contract receipt or an unavailable or invalid state.
        """
        destinations = request.destinations
        if not _signed_on_page(call) or not 1 <= len(destinations) <= MAX_DESTINATIONS:
            return ForkReply({"state": "unavailable"})
        count = len(destinations)
        if (
            len({destination.run_id for destination in destinations}) != count
            or len({destination.name for destination in destinations}) != count
        ):
            return ForkReply({"state": "invalid"})
        try:
            plan_bytes = await self.custody.get(call.tenant, request.plan_hash)
            plan = json.loads(plan_bytes)
            address = plan["source"]["address"]
            if hash_bytes(plan_bytes) != request.plan_hash or not isinstance(address, str):
                return ForkReply({"state": "unavailable"})
        except (BlobLost, KeyError, ValueError, TypeError):
            return ForkReply({"state": "unavailable"})
        result = await self.rows.start_fork(call, request, plan_bytes.decode(), address)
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
        return ForkReply(result or {"state": "unavailable"})

    async def choose(self, call: CallContext, request: LineChoice) -> ForkReply:
        """Select a destination and wake its waiting work.

        Args:
            call: Verified caller and scope.
            request: Fork group, destination and displayed generation.

        Returns:
            The contract receipt or an unavailable state.
        """
        if not _signed_on_page(call) or request.expected_generation < 1:
            return ForkReply({"state": "unavailable"})
        result = await self.rows.choose_fork(call, request)
        if result and result["state"] == "selected":
            await self.wake(call.application, request.destination, "")
        return ForkReply(result or {"state": "unavailable"})

    async def compare(self, call: CallContext, request: CompareLines) -> ForkReply:
        """Freeze or reopen the comparison of two lines.

        Args:
            call: Verified caller and scope.
            request: Runs and any displayed comparison, judge or revisions.

        Returns:
            The contract receipt or an unavailable state.
        """
        return ForkReply(await self.rows.compare_fork(call, request) or {"state": "unavailable"})
