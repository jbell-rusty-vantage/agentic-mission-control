"""Durable run loop. PostgreSQL decides what each hint or timeout releases."""

from contextlib import suppress
from datetime import timedelta
from typing import cast

from temporalio import workflow
from temporalio.common import RetryPolicy, VersioningBehavior
from temporalio.exceptions import ActivityError, ApplicationError, FailureError

with workflow.unsafe.imports_passed_through():
    from mission_control.domain.engine.scheduler.state import WokeBy
    from mission_control.domain.engine.temporal_names import RUN_WORKFLOW
    from mission_control.domain.engine.unit_wire import (
        WOKE_BY_HINT,
        Hint,
        RunInput,
        RunResultRef,
        TickInput,
        WorkList,
    )

from .work_list import execute_work


@workflow.defn(name=RUN_WORKFLOW, versioning_behavior=VersioningBehavior.PINNED)
class RunWorkflow:
    def __init__(self) -> None:
        self._hints: list[Hint] = []
        self._renew_requested = False

    @workflow.signal
    def hint(self, h: Hint) -> None:
        self._hints.append(h)

    @workflow.signal
    def renew_history(self) -> None:
        """Ask this scope to renew after its next durable tick and completed handlers."""
        self._renew_requested = True

    @workflow.run
    async def run(self, inp: RunInput) -> RunResultRef | None:
        woke: tuple[WokeBy, ...] = ("start",)
        info = workflow.info()
        while True:
            woke += tuple(cast(WokeBy, h.kind) for h in self._hints if h.kind in WOKE_BY_HINT)
            self._hints.clear()
            try:
                work = await workflow.execute_activity(
                    "tick",
                    TickInput(inp, workflow.uuid4(), woke),
                    result_type=WorkList,
                    task_queue=info.task_queue,
                    start_to_close_timeout=timedelta(seconds=60),
                    retry_policy=RetryPolicy(maximum_interval=timedelta(seconds=30)),
                )
            except ActivityError as error:
                if isinstance(error.cause, ApplicationError) and error.cause.type in {
                    "RUN_UNKNOWN",
                    "RUN_NOT_ACTIVE",
                }:
                    return None
                raise
            await execute_work(work, info.workflow_id, info.task_queue)
            if inp.prefix and info.parent and ("unit_settled" in woke or work.ended is not None):
                with suppress(FailureError):
                    await workflow.get_external_workflow_handle(info.parent.workflow_id).signal(
                        "hint", Hint("unit_settled", inp.prefix)
                    )
            if work.ended is not None:
                return RunResultRef(inp.run_id, work.ended)
            if work.more:
                woke = ("more",)
                continue
            woke = await self._await_next_tick(inp, work)

    async def _await_next_tick(self, inp: RunInput, work: WorkList) -> tuple[WokeBy, ...]:
        if self._renew_requested or workflow.info().is_continue_as_new_suggested():
            await workflow.wait_condition(workflow.all_handlers_finished)
            workflow.continue_as_new(inp)
        timeout = work.next_wake - workflow.now() if work.next_wake else timedelta(seconds=300)
        if timeout > timedelta(0):
            try:
                await workflow.wait_condition(
                    lambda: bool(self._hints) or self._renew_requested, timeout=timeout
                )
                return ()
            except TimeoutError:
                pass
        return ("timer",)
