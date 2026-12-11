"""Start, compare and select approved continuations of a provider point."""

from dataclasses import dataclass
from typing import Any, Protocol
from uuid import UUID

from mission_control.domain.surface.edge_types import CallContext


@dataclass(frozen=True)
class Destination:
    name: str
    run_id: UUID
    configuration_hash: str
    diff_hash: str


@dataclass(frozen=True)
class ForkStart:
    plan_ref: UUID
    plan_hash: str
    destinations: tuple[Destination, ...]


@dataclass(frozen=True)
class LineChoice:
    group: UUID
    destination: UUID
    expected_generation: int


@dataclass(frozen=True)
class CompareLines:
    left: UUID
    right: UUID
    snapshot_ref: UUID | None = None
    judge_run: UUID | None = None
    left_revision: UUID | None = None
    right_revision: UUID | None = None


class ForkGroupRows(Protocol):
    async def start_fork(
        self, call: CallContext, req: ForkStart, text: str, address: str
    ) -> dict[str, Any] | None: ...
    async def choose_fork(self, call: CallContext, req: LineChoice) -> dict[str, Any] | None: ...
    async def compare_fork(self, call: CallContext, req: CompareLines) -> dict[str, Any] | None: ...
