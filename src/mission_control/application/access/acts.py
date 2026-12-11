"""Stage, inspect and confirm acts for people through the people store."""

from mission_control.application.people.page_acts import (
    SIGNED_OPERATIONS,
    ActLookup,
    ActRequest,
    ActRows,
    PersonReply,
    RightRequest,
)
from mission_control.domain.surface.edge_types import CallContext


class PersonActs:
    """Carry staging, inspection and signed right changes to ActRows."""

    def __init__(self, rows: ActRows) -> None:
        self.rows = rows

    async def request(self, call: CallContext, data: ActRequest) -> PersonReply:
        """Park an available operation for the represented person."""
        if data.operation not in SIGNED_OPERATIONS:
            return PersonReply({"state": "unavailable"})
        return PersonReply(await self.rows.act(call, "request", None, data.operation, data.fields))

    async def show(self, call: CallContext, data: ActLookup) -> PersonReply:
        """Read a person’s pending act and its recorded result."""
        return PersonReply(await self.rows.act(call, "show", data.id, "", {}))

    async def change_workflow_right(self, call: CallContext, data: RightRequest) -> PersonReply:
        """Change one workflow right after a signed page confirmation."""
        if call.transport != "page" or not call.authority.get("passkey"):
            return PersonReply({"state": "fresh_assertion_required"})
        return PersonReply(await self.rows.right(call, data))
