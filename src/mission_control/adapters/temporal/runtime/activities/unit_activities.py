"""Retryable unit writes, with deterministic contract refusals surfaced to the workflow."""

from temporalio import activity
from temporalio.exceptions import ApplicationError

from mission_control.application.engine.unit_services import UnitServices
from mission_control.application.ports.run_ledger_port import LedgerRefusal
from mission_control.domain.engine.unit_wire import (
    ClaimHintInput,
    HintClaim,
    Settled,
    SettleInput,
    UnitRef,
)


class UnitActivities:
    def __init__(self, services: UnitServices) -> None:
        self.services = services

    @activity.defn(name="unit.wait_closed")
    async def wait_closed(self, unit: UnitRef) -> bool:
        gate = await self.services.read_gate(unit)
        return not gate.found or not gate.current or bool(gate.settled)

    @activity.defn(name="unit.settle_attempt")
    async def settle_attempt(self, inp: SettleInput) -> Settled:
        try:
            return await self.services.settle_attempt(inp)
        except LedgerRefusal as error:
            raise ApplicationError(error.code, type=error.code, non_retryable=True) from error

    @activity.defn(name="unit.claim_hint")
    async def claim_hint(self, inp: ClaimHintInput) -> HintClaim:
        try:
            return await self.services.claim_hint(inp)
        except LedgerRefusal as error:
            raise ApplicationError(error.code, type=error.code, non_retryable=True) from error
