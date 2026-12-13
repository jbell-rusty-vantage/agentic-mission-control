"""Resolve and prepare checkpoint decisions for ControlHandlers.

ReviewDesk reads the displayed review state from the run ledger, checks edited
bytes in custody and wakes the scheduler after an effective resolution.
"""

import base64
import binascii
from collections.abc import Awaitable, Callable, Mapping
from uuid import UUID

from mission_control.application.control.receipt_refusals import refusal_for
from mission_control.application.engine.output_edits import EditReply, check_edit_bytes
from mission_control.application.engine.review_inputs import (
    ControlPreview,
    EditCandidate,
    ReviewerInputs,
)
from mission_control.application.engine.task_rounds import ReviewDecision, ReviewReply
from mission_control.application.ports.blob_custody_port import BlobBytes
from mission_control.application.ports.run_starter_port import Wake
from mission_control.application.refusals import RefusalFactory
from mission_control.domain.engine.canonical_json import hash_bytes, hash_canonical
from mission_control.domain.json_value import JsonValue
from mission_control.domain.surface.edge_types import CallContext, Refusal

# Keep the wire bound on revise fields (the edge holds the decision id to 128 characters).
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
    """The payload fits its action, and `result_hash` is the hash of the two (the edge holds the
    kind, purpose and round to their limits)."""
    return (
        _payload_fits_action(request)
        and hash_canonical({"action": request.action, "payload": request.payload})
        == request.result_hash
    )


class ReviewDesk:
    """Prepare edits, preview control and apply signed checkpoint decisions."""

    def __init__(
        self,
        rows: ReviewerInputs,
        apply: ResolveReview,
        custody: BlobBytes,
        wake: Wake,
        refusals: RefusalFactory,
    ) -> None:
        self.rows = rows
        self.apply = apply
        self.custody = custody
        self.wake = wake
        self.refusals = refusals

    def _invalid(self, why: str) -> Refusal:
        return self.refusals.make("ACT_INVALID", reason="decision", why=why)

    async def resolve(self, call: CallContext, request: ReviewDecision) -> ReviewReply | Refusal:
        """Resolve a checkpoint after checking the decision. The edge has checked the passkey
        confirmation on the page (`needs`), so the authority names the passkey and the act.

        Args:
            call: Verified caller and page act authority.
            request: Displayed packet and signed checkpoint decision.

        Returns:
            The effective resolution's receipt, or the refusal of what the desk or the contract
            function found.
        """
        confirmed = call.authority_reader
        run, separator, address = request.task.partition("/")
        if not separator or not address:
            return self._invalid("`task` is `<run id>/<checkpoint address>`.")
        try:
            run_id, key, act_id = UUID(run), UUID(str(confirmed.passkey)), UUID(str(confirmed.act))
        except ValueError:
            return self._invalid("`task` does not start with a run id.")
        if not _valid_decision(request):
            return self._invalid(
                "The payload does not fit its action, or `result_hash` is not its hash."
            )
        result = await self.apply(call, run_id, address, key, act_id, request)
        if result is None:
            return self.refusals.make(
                "TARGET_UNAVAILABLE",
                reason="ineligible",
                why="No checkpoint round of that id is waiting for your decision.",
            )
        refused = refusal_for(result, self.refusals)
        if refused is not None:
            return refused
        if result.get("state") == "effective":
            await self.wake(call.application, run_id, str(result["scope"]))
        return ReviewReply(receipt=result)

    async def prepare_edit(self, call: CallContext, request: EditCandidate) -> EditReply | Refusal:
        """Validate replacement bytes before recording a displayed review candidate.

        Args:
            call: Verified reviewer and scope.
            request: Displayed parent revision and proposed replacement.
        """
        grant = await self.rows.edit_candidate(call, request, None, 0)
        if not grant or grant.get("state") != "editable":
            return refusal_for(grant, self.refusals) or self.refusals.make("TARGET_UNAVAILABLE")
        try:
            data = base64.b64decode(request.data_base64, validate=True)
        except (ValueError, binascii.Error):
            return self.refusals.make(
                "ACT_INVALID", reason="data_base64", why="`data_base64` is not base64."
            )
        refused = await check_edit_bytes(
            self.custody, call, grant, request.parent, data, self.refusals
        )
        if refused is not None:
            return refused
        result = await self.rows.edit_candidate(call, request, hash_bytes(data), len(data))
        return refusal_for(result, self.refusals) or EditReply(receipt=result or {})

    async def preview(self, call: CallContext, request: ControlPreview) -> EditReply | Refusal:
        """Read the stages and versions affected by a proposed checkpoint control.

        Args:
            call: Verified reviewer and scope.
            request: Checkpoint and proposed stop or go-back action.
        """
        result = await self.rows.preview_control(call, request)
        if result is None:
            return self.refusals.make(
                "TARGET_UNAVAILABLE", why="No waiting checkpoint round offers that control."
            )
        return EditReply(receipt=result)
