"""Report the free agent slots from actual running drive activities."""

import asyncio
from collections.abc import Callable
from typing import Any

from temporalio import activity
from temporalio.worker import ActivityInboundInterceptor, ExecuteActivityInput, Interceptor

from mission_control.application.ports.run_ledger_port import RunLedgerPort


class RunningActivities(Interceptor):
    def __init__(self) -> None:
        self._count = 0

    def count_running(self) -> int:
        return self._count

    def intercept_activity(
        self,
        next: ActivityInboundInterceptor,  # noqa: A002 -- SDK keyword parameter
    ) -> ActivityInboundInterceptor:
        counter = self

        class CountDrives(ActivityInboundInterceptor):
            async def execute_activity(self, input: ExecuteActivityInput) -> Any:  # noqa: A002
                if activity.info().activity_type != "drive_session":
                    return await self.next.execute_activity(input)
                counter._count += 1
                try:
                    return await self.next.execute_activity(input)
                finally:
                    counter._count -= 1

        return CountDrives(next)


class CapacityReporter:
    def __init__(
        self, ledger: RunLedgerPort, process: str, agent_slots: int, running: Callable[[], int]
    ) -> None:
        self.ledger = ledger
        self.process = process
        self.agent_slots = agent_slots
        self.running = running

    async def run_forever(self) -> None:
        while True:
            await self.ledger.report_capacity(
                self.process, "agent", self.agent_slots, max(0, self.agent_slots - self.running())
            )
            await asyncio.sleep(60)
