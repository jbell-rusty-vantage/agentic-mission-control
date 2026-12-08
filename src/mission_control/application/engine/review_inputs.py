"""Prepare a checked byte replacement or inspect the exact checkpoint control frontier."""

import base64
import binascii
from dataclasses import dataclass
from typing import Any, Literal, Protocol
from uuid import UUID

from mission_control.application.engine.output_edits import EditReply, check_edit_bytes
from mission_control.application.ports.blob_custody_port import BlobBytes
from mission_control.domain.engine.canonical_json import hash_bytes
from mission_control.domain.surface.edge_types import CallContext, OperationEntry


@dataclass(frozen=True)
class EditCandidate:
    run_id: UUID
    address: str
    round: int
    parent: UUID
    data_base64: str


@dataclass(frozen=True)
class ControlPreview:
    run_id: UUID
    address: str
    round: int
    action: Literal["stop", "go_back"]
    stage: str | None = None


class ReviewerInputs(Protocol):
    async def edit_candidate(
        self, call: CallContext, req: EditCandidate, digest: str | None, size: int
    ) -> dict[str, Any] | None: ...
    async def preview_control(
        self, call: CallContext, req: ControlPreview
    ) -> dict[str, Any] | None: ...


def review_inputs(rows: ReviewerInputs, custody: BlobBytes) -> tuple[OperationEntry, ...]:
    async def prepare(call: CallContext, req: EditCandidate) -> EditReply:
        grant = await rows.edit_candidate(call, req, None, 0)
        if not grant or grant.get("state") != "editable":
            return EditReply(grant or {"state": "unavailable"})
        try:
            data = base64.b64decode(req.data_base64, validate=True)
        except (ValueError, binascii.Error):
            return EditReply({"state": "invalid", "field": "data_base64"})
        invalid = await check_edit_bytes(custody, call, grant, req.parent, data)
        if invalid is not None:
            return invalid
        result = await rows.edit_candidate(call, req, hash_bytes(data), len(data))
        return EditReply(result or {"state": "unavailable"})

    async def show(call: CallContext, req: ControlPreview) -> EditReply:
        return EditReply(await rows.preview_control(call, req) or {"state": "unavailable"})

    return (
        OperationEntry(
            "prepare_review_edit",
            "act",
            frozenset({"person"}),
            True,
            ("mc.human-review",),
            "Checkpoint rounds",
            EditCandidate,
            EditReply,
            "Validate replacement bytes for this displayed review revision.",
            None,
            frozenset({"api"}),
            None,
            prepare,
        ),
        OperationEntry(
            "preview_review_control",
            "read",
            frozenset({"person"}),
            True,
            ("mc.human-review",),
            "Checkpoint rounds",
            ControlPreview,
            EditReply,
            "Inspect the concrete stages and versions affected by a checkpoint control.",
            None,
            frozenset({"api"}),
            None,
            show,
        ),
    )
