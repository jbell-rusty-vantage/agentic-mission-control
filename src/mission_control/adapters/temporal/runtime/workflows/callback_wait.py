"""Keep the admitted callback attempt outstanding until authoritative settlement or stop."""

import asyncio
from contextlib import suppress
from datetime import timedelta

from temporalio import workflow
from temporalio.common import VersioningBehavior
from temporalio.exceptions import FailureError

with workflow.unsafe.imports_passed_through():
    from mission_control.domain.engine.temporal_names import LEGACY_CALLBACK_WAIT
    from mission_control.domain.engine.unit_wire import (
        ClaimHintInput,
        Hint,
        HintClaim,
        SettleInput,
        UnitStart,
    )


@workflow.defn(name="mc.unit.wait.v1", versioning_behavior=VersioningBehavior.PINNED)
class CallbackWaitWorkflow:
    def __init__(self) -> None:
        self.hints = 0

    @workflow.signal
    def hint(self, hint: Hint) -> None:
        # A hint only schedules an authoritative ledger read. It cannot supply a callback.
        self.hints += 1

    @workflow.run
    async def run(self, start: UnitStart, carry: None) -> None:
        timeout = timedelta(seconds=60)
        try:
            while True:
                seen = self.hints
                if await workflow.execute_activity(
                    "unit.wait_closed",
                    start.unit,
                    result_type=bool,
                    start_to_close_timeout=timeout,
                ):
                    break

                def changed(seen: int = seen) -> bool:
                    return self.hints > seen

                await workflow.wait_condition(changed)
        except asyncio.CancelledError:
            await workflow.execute_activity(
                "unit.settle_attempt",
                SettleInput(start.unit, "stopped"),
                start_to_close_timeout=timeout,
            )
        claim = await workflow.execute_activity(
            "unit.claim_hint",
            ClaimHintInput(start.unit, start.scope_workflow_id),
            result_type=HintClaim,
            start_to_close_timeout=timeout,
        )
        if claim.needed:
            with suppress(FailureError):
                await workflow.get_external_workflow_handle(start.scope_workflow_id).signal(
                    "hint", Hint("unit_settled", start.unit.address, start.unit.attempt)
                )


@workflow.defn(name=LEGACY_CALLBACK_WAIT, versioning_behavior=VersioningBehavior.PINNED)
class LegacyCallbackWaitWorkflow(CallbackWaitWorkflow):
    """Continue serving callbacks whose Temporal workflow type was already recorded."""

    @workflow.run
    async def run(self, start: UnitStart, carry: None) -> None:
        await super().run(start, carry)
