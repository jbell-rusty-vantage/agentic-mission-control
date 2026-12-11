"""Resolve and prepare checkpoint decisions for ControlHandlers.

ReviewDesk reads the displayed review state from the run ledger, checks edited
bytes in custody and wakes the scheduler after an effective resolution.
"""

import base64
import binascii
from collections.abc import Awaitable, Callable, Mapping
from uuid import UUID

from mission_control.application.engine.output_edits import EditReply, check_edit_bytes
from mission_control.application.engine.review_inputs import (
    ControlPreview,
    EditCandidate,
    ReviewerInputs,
)
from mission_control.application.engine.task_rounds import ReviewDecision, ReviewReply
from mission_control.application.ports.blob_custody_port import BlobBytes
from mission_control.application.ports.run_starter_port import Wake
from mission_control.domain.engine.canonical_json import hash_bytes, hash_canonical
from mission_control.domain.json_value import JsonValue
from mission_control.domain.surface.edge_types import CallContext

# The ledger stores a round as a PostgreSQL integer.
MAX_ROUND = 2**31 - 1
# Keep the wire bounds on decision IDs and revise fields.
MAX_DECISION_ID_LENGTH = 128
MAX_REVISION_FIELD_BYTES = 8192

ResolveReview = Callable[
    [CallContext, UUID, str, UUID, UUID, ReviewDecision],
    Awaitable[Mapping[str, JsonValue] | None],
]


def _payload_fits_action(decision: ReviewDecision) -> bool:
    """Check the exact fields and value types required by the selected checkpoint action."""
    payload = decision.payload
    if decision.action == "accept":
        refs = payload.get("revisions")
        return (
            set(payload) == {"revisions"}
            and isinstance(refs, list)
            and all(isinstance(ref, str) for ref in refs)
        )
    if decision.action == "revise":
        return set(payload) == {"producer", "revision", "feedback"} and all(
            isinstance(value, str) and 0 < len(value.encode()) <= MAX_REVISION_FIELD_BYTES
            for value in payload.values()
        )
    if decision.action == "redo":
        return (
            {"producer", "initial_boundary"}
            <= set(payload)
            <= {"producer", "initial_boundary", "clean"}
            and all(isinstance(payload[key], str) for key in ("producer", "initial_boundary"))
            and isinstance(payload.get("clean", False), bool)
        )
    if decision.action == "edit_it_yourself":
        if set(payload) != {"parent", "expected_head", "edited_ref", "digest"} or not all(
            isinstance(value, str) for value in payload.values()
        ):
            return False
        try:
            for name in ("parent", "expected_head", "edited_ref"):
                UUID(str(payload[name]))
        except ValueError:
            return False
        return True
    if decision.action in ("stop", "go_back"):
        names = {"scope", "line", "cycle", "generation", "frontier_hash"}
        if decision.action == "go_back":
            names.add("stage")
        return (
            set(payload) == names
            and all(isinstance(payload[name], str) for name in names - {"cycle", "generation"})
            and all(
                type(payload[name]) is int and int(str(payload[name])) > 0
                for name in ("cycle", "generation")
            )
        )
    return False


def _valid_decision(request: ReviewDecision) -> bool:
    return (
        request.kind == "checkpoint"
        and _payload_fits_action(request)
        and request.purpose == "checkpoint"
        and 0 < len(request.decision_id) <= MAX_DECISION_ID_LENGTH
        and hash_canonical({"action": request.action, "payload": request.payload})
        == request.result_hash
    )


class ReviewDesk:
    """Prepare edits, preview control and apply signed checkpoint decisions."""

    def __init__(
        self, rows: ReviewerInputs, apply: ResolveReview, custody: BlobBytes, wake: Wake
    ) -> None:
        self.rows = rows
        self.apply = apply
        self.custody = custody
        self.wake = wake

    async def resolve(self, call: CallContext, request: ReviewDecision) -> ReviewReply:
        """Resolve a checkpoint after checking the page signature and decision.

        Args:
            call: Verified caller and page act authority.
            request: Displayed packet and signed checkpoint decision.
        """
        actor_key = call.authority.get("passkey")
        act_ref = call.authority.get("act")
        if (
            call.transport != "page"
            or not isinstance(actor_key, str)
            or not isinstance(act_ref, str)
        ):
            return ReviewReply(receipt={"state": "fresh_assertion_required"})

        run, separator, address = request.task.partition("/")
        if not separator or not address or not 0 < request.round <= MAX_ROUND:
            return ReviewReply(receipt={"state": "invalid"})
        try:
            run_id, key, act_id = UUID(run), UUID(actor_key), UUID(act_ref)
        except ValueError:
            return ReviewReply(receipt={"state": "invalid"})
        if not _valid_decision(request):
            return ReviewReply(receipt={"state": "invalid"})

        result = await self.apply(call, run_id, address, key, act_id, request)
        if result and result.get("state") == "effective":
            await self.wake(call.application, run_id, str(result["scope"]))
        return ReviewReply(receipt=result or {"state": "ineligible"})

    async def prepare_edit(self, call: CallContext, request: EditCandidate) -> EditReply:
        """Validate replacement bytes before recording a displayed review candidate.

        Args:
            call: Verified reviewer and scope.
            request: Displayed parent revision and proposed replacement.
        """
        grant = await self.rows.edit_candidate(call, request, None, 0)
        if not grant or grant.get("state") != "editable":
            return EditReply(receipt=grant or {"state": "unavailable"})
        try:
            data = base64.b64decode(request.data_base64, validate=True)
        except (ValueError, binascii.Error):
            return EditReply(receipt={"state": "invalid", "field": "data_base64"})
        invalid = await check_edit_bytes(self.custody, call, grant, request.parent, data)
        if invalid is not None:
            return invalid
        result = await self.rows.edit_candidate(call, request, hash_bytes(data), len(data))
        return EditReply(receipt=result or {"state": "unavailable"})

    async def preview(self, call: CallContext, request: ControlPreview) -> EditReply:
        """Read the stages and versions affected by a proposed checkpoint control.

        Args:
            call: Verified reviewer and scope.
            request: Checkpoint and proposed stop or go-back action.
        """
        result = await self.rows.preview_control(call, request)
        return EditReply(receipt=result or {"state": "unavailable"})
