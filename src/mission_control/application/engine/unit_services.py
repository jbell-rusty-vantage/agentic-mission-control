"""Unit-side use cases over the run ledger and the submitted-output read."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Protocol
from uuid import UUID

from mission_control.domain.engine.canonical_json import Hash
from mission_control.domain.engine.scheduler.state import ConditionKind, SavedOutput
from mission_control.domain.engine.unit_wire import (
    ClaimHintInput,
    HintClaim,
    SealedPlanRow,
    Settled,
    SettleInput,
    UnitGate,
    UnitRef,
)
from mission_control.domain.surface.edge_types import JsonValue

if TYPE_CHECKING:
    from mission_control.application.ports.run_ledger_port import RunLedgerPort


class SubmittedOutputs(Protocol):
    async def list_submitted(self, unit: UnitRef) -> Sequence[SavedOutput]: ...


class UnitServices:
    def __init__(self, ledger: RunLedgerPort, submitted: SubmittedOutputs) -> None:
        self._ledger = ledger
        self._submitted = submitted

    async def claim_commands(
        self, unit: UnitRef, session: int, token: UUID, driver: tuple[int, int], known: list[str]
    ) -> JsonValue:
        return await self._ledger.claim_commands(unit, session, token, driver, known)

    async def mark_command_applied(
        self, unit: UnitRef, session: int, received: int, token: UUID, boundary: str
    ) -> JsonValue:
        return await self._ledger.mark_command_applied(unit, session, received, token, boundary)

    async def read_gate(self, unit: UnitRef) -> UnitGate:
        return await self._ledger.unit_gate(unit)

    async def read_plan(self, unit: UnitRef) -> SealedPlanRow:
        return await self._ledger.unit_plan(unit)

    async def record_session_started(
        self,
        unit: UnitRef,
        session: int,
        configuration_hash: Hash,
        instruction_hash: Hash,
        tools_hash: Hash,
        placements: Sequence[Mapping[str, JsonValue]],
    ) -> bool:
        return await self._ledger.record_session_started(
            unit,
            session,
            configuration_hash,
            instruction_hash,
            tools_hash,
            placements,
        )

    async def record_alive(self, unit: UnitRef) -> bool:
        return await self._ledger.record_alive(unit)

    async def record_condition(
        self,
        unit: UnitRef,
        session: int,
        wait_id: str,
        condition: ConditionKind,
        workspace_hash: str | None = None,
    ) -> bool:
        if workspace_hash is not None:
            return await self._ledger.record_unit_condition(
                unit, session, wait_id, condition, workspace_hash
            )
        return await self._ledger.record_unit_condition(unit, session, wait_id, condition)

    async def settle_attempt(self, inp: SettleInput) -> Settled:
        outputs = await self._submitted.list_submitted(inp.unit)
        return Settled(await self._ledger.settle_unit_attempt(inp.unit, inp.settlement, outputs))

    async def claim_hint(self, inp: ClaimHintInput) -> HintClaim:
        return HintClaim(await self._ledger.claim_hint(inp.unit))
