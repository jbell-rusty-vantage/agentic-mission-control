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
    @workflow.run
    async def run(self, start: UnitStart, carry: None) -> None:
        outcome: SettlementClass = "stopped"
        with suppress(asyncio.CancelledError):
            outcome = cast(
                SettlementClass,
                await workflow.execute_activity(
                    "unit.compute",
                    start,
                    start_to_close_timeout=timedelta(seconds=90),
                    result_type=str,
                    retry_policy=RetryPolicy(maximum_interval=timedelta(seconds=5)),
                ),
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
