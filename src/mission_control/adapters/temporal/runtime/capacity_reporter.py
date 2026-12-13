"""Report the free agent slots from actual running drive activities."""

import asyncio
import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from time import monotonic_ns
from typing import Any

from temporalio import activity
from temporalio.worker import ActivityInboundInterceptor, ExecuteActivityInput, Interceptor

from mission_control.application.ports.run_ledger_port import RunLedgerPort

log = logging.getLogger(__name__)


@dataclass
class DrivePermit:
    workflow: str
    held: bool = False
    waits: int = 0
    other_tools: int = 0
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class RunningActivities(Interceptor):
    def __init__(self, agent_slots: int) -> None:
        self._slots = asyncio.Semaphore(agent_slots)
        self.changed = asyncio.Event()
        self._count = 0
        self._current: ContextVar[DrivePermit | None] = ContextVar("drive_permit", default=None)

    def count_running(self) -> int:
        return self._count

    async def _acquire(self, permit: DrivePermit) -> None:
        heartbeat = asyncio.create_task(self._heartbeat_waiter()) if self._slots.locked() else None
        try:
            await self._slots.acquire()
            permit.held = True
            self._count += 1
            self._observe(permit, "acquired")
        finally:
            if heartbeat is not None:
                heartbeat.cancel()
                await asyncio.gather(heartbeat, return_exceptions=True)

    def _release(self, permit: DrivePermit) -> None:
        if permit.held:
            permit.held = False
            self._count -= 1
            self._slots.release()
            self._observe(permit, "released")

    def _observe(self, permit: DrivePermit, transition: str) -> None:
        self.changed.set()
        if permit.workflow:
            log.info(
                "drive_slot workflow=%s state=%s active=%d clock_ns=%d",
                permit.workflow,
                transition,
                self._count,
                monotonic_ns(),
            )

    @asynccontextmanager
    async def drive_slot(self, workflow: str = "") -> AsyncIterator[None]:
        """Keep a queued drive cancellable and preserve its checkpoint until a slot opens."""
        permit = DrivePermit(workflow)
        token = self._current.set(permit)
        try:
            await self._acquire(permit)
            yield
        finally:
            self._release(permit)
            self._current.reset(token)

    @asynccontextmanager
    async def tool_slot(self, waiting: bool) -> AsyncIterator[None]:
        """Park a parent when only child wait calls remain in its concurrent tool batch."""
        permit = self._current.get()
        if permit is None:
            yield
            return
        async with permit.lock:
            if waiting:
                permit.waits += 1
                if not permit.other_tools:
                    self._release(permit)
            else:
                if not permit.held:
                    await self._acquire(permit)
                permit.other_tools += 1
        try:
            yield
        finally:
            async with permit.lock:
                if waiting:
                    permit.waits -= 1
                else:
                    permit.other_tools -= 1
                if permit.waits and not permit.other_tools:
                    self._release(permit)
                elif not permit.held:
                    await self._acquire(permit)

    async def _heartbeat_waiter(self) -> None:
        details = tuple(activity.info().heartbeat_details)
        while True:
            activity.heartbeat(*details)
            await asyncio.sleep(5)

    def intercept_activity(
        self,
        next: ActivityInboundInterceptor,  # noqa: A002 -- SDK keyword parameter
    ) -> ActivityInboundInterceptor:
        counter = self

        class CountDrives(ActivityInboundInterceptor):
            async def execute_activity(self, input: ExecuteActivityInput) -> Any:  # noqa: A002
                info = activity.info()
                if info.activity_type not in ("drive_session", "mc.drive_child_exchange.v1"):
                    return await self.next.execute_activity(input)
                async with counter.drive_slot(info.workflow_id or ""):
                    start = monotonic_ns()
                    try:
                        return await self.next.execute_activity(input)
                    finally:
                        log.info(
                            "drive_interval pid=%d start_ns=%d end_ns=%d workflow=%s activity=%s",
                            os.getpid(),
                            start,
                            monotonic_ns(),
                            info.workflow_id,
                            info.activity_id,
                        )

        return CountDrives(next)


class CapacityReporter:
    def __init__(
        self, ledger: RunLedgerPort, process: str, agent_slots: int, running: RunningActivities
    ) -> None:
        self.ledger = ledger
        self.process = process
        self.agent_slots = agent_slots
        self.running = running

    async def run_forever(self) -> None:
        try:
            while True:
                # Clear before sampling so a change during the write triggers another report.
                # Concurrent releases coalesce. The semaphore remains the actual execution limit.
                self.running.changed.clear()
                free = max(0, self.agent_slots - self.running.count_running())
                await self.ledger.report_capacity(self.process, "agent", self.agent_slots, free)
                try:
                    await asyncio.wait_for(self.running.changed.wait(), timeout=60)
                except TimeoutError:
                    continue
        except asyncio.CancelledError:
            # Withdraw a draining worker promptly. Abrupt losses still use the ledger expiry.
            try:
                async with asyncio.timeout(2):
                    await self.ledger.report_capacity(self.process, "agent", self.agent_slots, 0)
            except (TimeoutError, OSError):
                log.warning("Could not withdraw agent capacity on shutdown")
            raise
