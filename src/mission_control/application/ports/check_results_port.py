"""PostgreSQL records draft checks and supplies their locks to the draft compiler."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal, Protocol
from uuid import UUID

from mission_control.domain.engine.canonical_json import (
    Hash,
)
from mission_control.domain.engine.compiler.compile_types import (
    Lock,
    WorldRead,
)
from mission_control.domain.engine.compiler.findings import OpenItem, Refusal
from mission_control.domain.engine.compiler.findings import Warning as CompileWarning
from mission_control.domain.launch.launch_types import WorkflowId
from mission_control.domain.surface.edge_types import CallContext

Outcome = Literal["passed", "refused", "open"]


class PassingCheck(Protocol):
    """A recorded passing check that can authorize recompilation."""

    @property
    def manifest_hash(self) -> str: ...
    @property
    def forecast_hash(self) -> str | None: ...
    @property
    def id(self) -> UUID: ...


class StoredLock(Protocol):
    """The entries recorded for a passing check."""

    @property
    def entries(self) -> object: ...


class CheckResultsPort(Protocol):
    """Record compile findings and recover the passing check for a lock."""

    async def check_result_by_lock(
        self, call: CallContext, lock_hash: str, workflow_id: UUID, manifest_hash: str
    ) -> PassingCheck | None: ...

    async def lock_by_hash(self, call: CallContext, lock_hash: str) -> StoredLock | None: ...

    async def record_check(
        self,
        call: CallContext,
        workflow_id: WorkflowId,
        manifest_hash: Hash,
        world_read: WorldRead,
        outcome: Outcome,
        refusals: Sequence[Refusal],
        open_items: Sequence[OpenItem],
        warnings: Sequence[CompileWarning],
        forecast_hash: Hash | None,
        lock: Lock | None,
    ) -> UUID: ...
