"""One independent Temporal execution per exchange with a stable request identity."""

from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy, VersioningBehavior

with workflow.unsafe.imports_passed_through():
    from mission_control.application.engine.child_broker import ChildExchange


@workflow.defn(name="mc.subagent.exchange.v1", versioning_behavior=VersioningBehavior.PINNED)
class ChildExchangeWorkflow:
    @workflow.run
    async def run(self, exchange: ChildExchange) -> None:
        await workflow.execute_activity(
            "mc.drive_child_exchange.v1",
            exchange,
            start_to_close_timeout=timedelta(minutes=3),
            retry_policy=RetryPolicy(maximum_attempts=3),
        )
