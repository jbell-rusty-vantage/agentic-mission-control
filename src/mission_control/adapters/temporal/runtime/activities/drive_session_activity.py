"""Temporal activity entry points for an agent session."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from functools import wraps
from typing import ParamSpec, TypeVar

from temporalio import activity
from temporalio.exceptions import ApplicationError

from mission_control.application.engine.session_activities import SessionActivities
from mission_control.application.ports.faults import ServiceUnavailable, StoreUnavailable
from mission_control.application.ports.provider_port import (
    PointHandle,
    ProviderRefused,
    TurnUncertain,
)
from mission_control.domain.engine.session_wire import DriveOutcome, SessionClose, SessionState
from mission_control.domain.engine.unit_wire import UnitStart

P = ParamSpec("P")
T = TypeVar("T")


def registered[**P, T](fn: Callable[P, Awaitable[T]]) -> Callable[P, Awaitable[T]]:
    @wraps(fn)
    async def call(*args: P.args, **kwargs: P.kwargs) -> T:
        try:
            return await fn(*args, **kwargs)
        except (ServiceUnavailable, StoreUnavailable, ProviderRefused, TurnUncertain):
            raise
        except Exception as error:
            raise ApplicationError(str(error), type="ProviderDefect", non_retryable=True) from error

    return activity.defn(call)


class SessionActivityRegistrations:
    def __init__(self, sessions: SessionActivities) -> None:
        self.sessions = sessions

    @registered
    async def prepare_session(self, start: UnitStart) -> SessionState:
        async def beat() -> None:
            while True:
                activity.heartbeat()
                await asyncio.sleep(20)

        beating = asyncio.create_task(beat())
        try:
            return await self.sessions.prepare_session(start)
        finally:
            beating.cancel()

    @registered
    async def deliver_plan(self, state: SessionState) -> SessionState:
        return await self.sessions.deliver_plan(state)

    @registered
    async def drive_session(self, state: SessionState, repairs: int, drives: int) -> DriveOutcome:
        beats = 0
        alive: list[asyncio.Task[bool]] = []

        def beat(point: PointHandle | None) -> None:
            nonlocal beats
            activity.heartbeat(dict(point.handle) if point else None)
            beats += 1
            while alive and alive[0].done():
                alive.pop(0).result()
            if beats % 2 == 0:
                alive.append(asyncio.create_task(self.sessions.units.record_alive(state.unit)))

        try:
            return await self.sessions.drive_session(
                state, repairs, drives, activity.info().attempt, beat
            )
        finally:
            if alive:
                await asyncio.gather(*alive)

    @registered
    async def relay_session(self, state: SessionState) -> SessionState:
        return await self.sessions.relay_session(state)

    @registered
    async def read_release(self, state: SessionState) -> SessionState:
        return await self.sessions.read_release(state)

    @registered
    async def check_outputs(self, state: SessionState) -> SessionState:
        return await self.sessions.check_outputs(state)

    @registered
    async def collect_and_snapshot(self, state: SessionState) -> SessionState:
        return await self.sessions.collect_and_snapshot(state)

    @registered
    async def end_session(self, close: SessionClose) -> None:
        await self.sessions.end_session(close)

    @registered
    async def teardown(self, state: SessionState) -> None:
        await self.sessions.teardown(state)

    def activities(self) -> list[Callable[..., Awaitable[object]]]:
        return [
            self.prepare_session,
            self.deliver_plan,
            self.drive_session,
            self.relay_session,
            self.read_release,
            self.check_outputs,
            self.collect_and_snapshot,
            self.end_session,
            self.teardown,
        ]
