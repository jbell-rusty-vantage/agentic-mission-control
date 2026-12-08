"""Give one calling attempt ownership of the separately identified covered run."""

import asyncio
from contextlib import suppress
from datetime import timedelta

from temporalio import workflow
from temporalio.common import VersioningBehavior
from temporalio.exceptions import ActivityError, ApplicationError, FailureError

with workflow.unsafe.imports_passed_through():
    from mission_control.domain.engine.unit_wire import (
        ClaimHintInput,
        Hint,
        HintClaim,
        SettleInput,
        SettlementClass,
        UnitStart,
    )


async def follow_callee(start: UnitStart, activity_deadline: timedelta) -> SettlementClass:
    await workflow.execute_activity(
        "call.start",
        start,
        start_to_close_timeout=activity_deadline,
        cancellation_type=workflow.ActivityCancellationType.WAIT_CANCELLATION_COMPLETED,
    )
    result: SettlementClass | None = None
    while result is None:
        result = await workflow.execute_activity(
            "call.reconcile", start, start_to_close_timeout=activity_deadline
        )
        if result is None:
            await workflow.sleep(1)
    return result


async def stop_callee(start: UnitStart, activity_deadline: timedelta) -> None:
    outstanding = await workflow.execute_activity(
        "call.cancel", start, start_to_close_timeout=activity_deadline, result_type=bool
    )
    while outstanding:
        terminal = await workflow.execute_activity(
            "call.ended", start, start_to_close_timeout=activity_deadline, result_type=bool
        )
        if terminal:
            break
        await workflow.sleep(1)


@workflow.defn(name="mc.unit.call.v1", versioning_behavior=VersioningBehavior.PINNED)
class CallUnitWorkflow:
    @workflow.run
    async def run(self, start: UnitStart, carry: None) -> None:
        activity_deadline = timedelta(seconds=60)
        try:
            result = await follow_callee(start, activity_deadline)
        except ActivityError as error:
            if (
                not isinstance(error.cause, ApplicationError)
                or error.cause.type != "CoveredInputRefused"
            ):
                raise
            result = "refused"
        except asyncio.CancelledError:
            await stop_callee(start, activity_deadline)
            result = "stopped"
        await workflow.execute_activity(
            "unit.settle_attempt",
            SettleInput(start.unit, result),
            start_to_close_timeout=activity_deadline,
        )
        claim = await workflow.execute_activity(
            "unit.claim_hint",
            ClaimHintInput(start.unit, start.scope_workflow_id),
            result_type=HintClaim,
            start_to_close_timeout=activity_deadline,
        )
        if claim.needed:
            with suppress(FailureError):
                await workflow.get_external_workflow_handle(start.scope_workflow_id).signal(
                    "hint", Hint("unit_settled", start.unit.address, start.unit.attempt)
                )
