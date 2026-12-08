"""Start, compare and select approved continuations of a provider point."""

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Protocol
from uuid import UUID

from mission_control.application.engine.fork_plans import ForkReply
from mission_control.application.ports.blob_custody_port import BlobBytes, BlobLost
from mission_control.application.ports.run_starter_port import RunStarterPort
from mission_control.domain.engine.canonical_json import hash_bytes
from mission_control.domain.engine.unit_wire import RunInput
from mission_control.domain.surface.edge_types import CallContext, OperationEntry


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


def group_operations(
    rows: ForkGroupRows,
    custody: BlobBytes,
    starter: RunStarterPort,
    wake: Callable[[str, UUID, str], Awaitable[None]],
) -> tuple[OperationEntry, ...]:
    def asserted(call: CallContext) -> bool:
        return call.transport == "page" and all(
            isinstance(call.authority.get(key), str) for key in ("passkey", "act")
        )

    async def start(call: CallContext, req: ForkStart) -> ForkReply:
        if not asserted(call) or not 1 <= len(req.destinations) <= 16:
            return ForkReply({"state": "unavailable"})
        if len({d.run_id for d in req.destinations}) != len(req.destinations) or len(
            {d.name for d in req.destinations}
        ) != len(req.destinations):
            return ForkReply({"state": "invalid"})
        try:
            raw = await custody.get(call.tenant, req.plan_hash)
            plan = json.loads(raw)
            address = plan["source"]["address"]
            if hash_bytes(raw) != req.plan_hash or not isinstance(address, str):
                return ForkReply({"state": "unavailable"})
        except (BlobLost, KeyError, ValueError, TypeError):
            return ForkReply({"state": "unavailable"})
        result = await rows.start_fork(call, req, raw.decode(), address)
        if result and result["state"] == "started":
            for destination in req.destinations:
                await starter.start(RunInput(destination.run_id, call.tenant, call.application, ""))
        return ForkReply(result or {"state": "unavailable"})

    async def choose(call: CallContext, req: LineChoice) -> ForkReply:
        if not asserted(call) or req.expected_generation < 1:
            return ForkReply({"state": "unavailable"})
        result = await rows.choose_fork(call, req)
        if result and result["state"] == "selected":
            await wake(call.application, req.destination, "")
        return ForkReply(result or {"state": "unavailable"})

    async def compare(call: CallContext, req: CompareLines) -> ForkReply:
        return ForkReply(await rows.compare_fork(call, req) or {"state": "unavailable"})

    return (
        OperationEntry(
            "fork_at_point",
            "act",
            frozenset({"person"}),
            True,
            ("mc.run-control",),
            "Fork planner",
            ForkStart,
            ForkReply,
            "Start the approved destinations of the displayed fork as one reserved group.",
            None,
            frozenset({"page"}),
            None,
            start,
        ),
        OperationEntry(
            "choose_line",
            "act",
            frozenset({"person"}),
            True,
            ("mc.run-control",),
            "Fork planner",
            LineChoice,
            ForkReply,
            "Choose a destination at the displayed generation and wake its waiting work.",
            None,
            frozenset({"page"}),
            None,
            choose,
        ),
        OperationEntry(
            "compare_lines",
            "read",
            frozenset({"agent", "person"}),
            False,
            ("mc.run-control",),
            "Fork planner",
            CompareLines,
            ForkReply,
            "Freeze or reopen two authorized lines at their accounting and output cutoffs.",
            "steer",
            frozenset({"api", "mcp", "cli"}),
            None,
            compare,
        ),
    )
