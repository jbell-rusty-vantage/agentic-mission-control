"""Stage, inspect and confirm acts for people through the people store."""

from mission_control.application.control.receipt_refusals import refusal_for
from mission_control.application.people.page_acts import (
    ActLookup,
    ActRequest,
    ActRows,
    LaunchDelegationRequest,
    PersonReply,
    RightRequest,
)
from mission_control.application.refusals import RefusalFactory
from mission_control.domain.surface.edge_types import CallContext, Refusal


class PersonActs:
    """Carry staging, inspection and signed right changes to ActRows.

    Used by: AccessHandlers. Calls: ActRows.
    """

    def __init__(self, rows: ActRows, signed: frozenset[str], refusals: RefusalFactory) -> None:
        """Hold the people store and the acts a person may sign on a page.

        Args:
            rows: The people store that stages, shows and settles acts.
            signed: The published names of the specs marked `signed_on_page`.
            refusals: Make the refusals of what the store finds.
        """
        self.rows = rows
        self.signed = signed
        self.refusals = refusals

    async def request(self, call: CallContext, data: ActRequest) -> PersonReply | Refusal:
        """Park an available operation for the represented person."""
        if data.operation not in self.signed:
            return self.refusals.make(
                "ACT_INVALID",
                reason="not_signed_on_page",
                why=f"`{data.operation}` is not an act a person confirms on its page.",
            )
        receipt = await self.rows.act(call, "request", None, data.operation, data.fields)
        return refusal_for(receipt, self.refusals) or PersonReply(receipt)

    async def show(self, call: CallContext, data: ActLookup) -> PersonReply | Refusal:
        """Read a personÃ¢â‚¬â„¢s pending act and its recorded result."""
        receipt = await self.rows.act(call, "show", data.id, "", {})
        return refusal_for(receipt, self.refusals) or PersonReply(receipt)

    async def change_launch_delegation(
        self, call: CallContext, data: LaunchDelegationRequest
    ) -> PersonReply | Refusal:
        """Apply the exact delegation the sponsor just signed."""
        receipt = await self.rows.delegation(call, data)
        return refusal_for(receipt, self.refusals) or PersonReply(receipt)

    async def change_workflow_right(
        self, call: CallContext, data: RightRequest
    ) -> PersonReply | Refusal:
        """Change one workflow right; the edge has checked its passkey confirmation (`needs`)."""
        receipt = await self.rows.right(call, data)
        return refusal_for(receipt, self.refusals) or PersonReply(receipt)
