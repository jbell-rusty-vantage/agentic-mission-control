"""Define the ledger interface and request types for preparing checkpoint decisions."""

from dataclasses import dataclass
from typing import Any, Literal, Protocol
from uuid import UUID

from mission_control.domain.surface.edge_types import CallContext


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
