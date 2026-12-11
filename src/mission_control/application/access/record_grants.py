"""Change a person's grants to readers of the run record."""

from mission_control.application.ports.blob_custody_port import BlobScope
from mission_control.application.ports.session_recorder_port import SessionRecorderPort
from mission_control.application.record.record_stream import RecordGrantRequest, RecordReply
from mission_control.domain.record.entry_address import parse_read_address
from mission_control.domain.surface.edge_types import CallContext


class RecordGrants:
    """Check the record address and represented person before changing a grant."""

    def __init__(self, rows: SessionRecorderPort) -> None:
        self.rows = rows

    async def change(self, call: CallContext, request: RecordGrantRequest) -> RecordReply:
        """Change the grant on a live subtree or finished run archive."""
        prefix = parse_read_address(request.prefix)
        if prefix is None or prefix.entry is not None:
            return RecordReply({"state": "invalid"})
        actor = call.actor_chain[-1]
        if len(call.actor_chain) != 1 or actor.kind != "person" or actor.principal != call.subject:
            return RecordReply({"state": "unavailable"})
        result = await self.rows.set_record_grant(
            BlobScope(call.tenant, call.application),
            request.run_id,
            actor.principal,
            request.reader,
            request.prefix,
            request.enabled,
            request.purpose,
        )
        return RecordReply(result)
