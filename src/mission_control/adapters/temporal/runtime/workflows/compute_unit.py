"""Run a deterministic compute activity and settle its admitted unit without an agent session."""

import asyncio
from contextlib import suppress
from datetime import timedelta
from typing import cast

from temporalio import workflow
from temporalio.common import RetryPolicy, VersioningBehavior
from temporalio.exceptions import FailureError

with workflow.unsafe.imports_passed_through():
    from mission_control.domain.engine.unit_wire import (
        ClaimHintInput,
        Hint,
        HintClaim,
        SettleInput,
        SettlementClass,
        UnitStart,
    )


@workflow.defn(name="mc.unit.compute.v1", versioning_behavior=VersioningBehavior.PINNED)
class ComputeUnitWorkflow:
    def __init__(self) -> None:
        self.waiting: tuple[str, int] | None = None
        self.consumed = False
        self.awake = False

    @workflow.signal(name="knowledge_wake")
    def knowledge_wake(self, correlation: str, attempt: int) -> None:
        # A hint carries no data or authority. Only the next signed status can settle the unit.
        if not self.consumed and self.waiting == (correlation, attempt):
            self.consumed = True
            self.awake = True

    async def collect(self, start: UnitStart) -> SettlementClass:
        delay = 1
        while True:
            value = await workflow.execute_activity(
                "unit.compute",
                start,
                start_to_close_timeout=timedelta(seconds=90),
                result_type=str,
                retry_policy=RetryPolicy(maximum_interval=timedelta(seconds=5)),
            )
            if start.kind != "knowledge" or not value.startswith("pending:"):
                return cast(SettlementClass, value)
            self.waiting = (value.removeprefix("pending:"), start.unit.attempt)
            with suppress(TimeoutError):
                await workflow.wait_condition(lambda: self.awake, timeout=timedelta(seconds=delay))
            self.waiting = None
            self.awake = False
            delay = min(delay * 2, 60)
            if workflow.info().is_continue_as_new_suggested():
                workflow.continue_as_new(args=[start, None])

    @workflow.run
    async def run(self, start: UnitStart, carry: None) -> None:
        outcome: SettlementClass = "stopped"
        try:
            outcome = await self.collect(start)
        except asyncio.CancelledError:
            self.waiting = None
        if start.kind == "knowledge" and outcome == "stopped":
            await workflow.execute_activity(
                "unit.cancel_knowledge",
                start,
                start_to_close_timeout=timedelta(seconds=60),
                retry_policy=RetryPolicy(maximum_interval=timedelta(seconds=15)),
            )
        await workflow.execute_activity(
            "unit.settle_attempt",
            SettleInput(start.unit, outcome),
            start_to_close_timeout=timedelta(seconds=60),
        )
        claim = await workflow.execute_activity(
            "unit.claim_hint",
            ClaimHintInput(start.unit, start.scope_workflow_id),
            result_type=HintClaim,
            start_to_close_timeout=timedelta(seconds=60),
        )
        if claim.needed:
            with suppress(FailureError):
                await workflow.get_external_workflow_handle(start.scope_workflow_id).signal(
                    "hint", Hint("operator_done", start.unit.address, start.unit.attempt)
                )
