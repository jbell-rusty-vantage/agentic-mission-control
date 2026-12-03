"""Prove a superseded claim cannot abandon the newer driver's open record."""

import asyncio

import pytest

from mission_control.adapters.postgres.postgres_session_recorder import (
    DriverSuperseded,
    record_driver,
)
from mission_control.adapters.postgres.scope import Scope
from mission_control.adapters.postgres.wrappers import functions
from mission_control.adapters.providers.deep_agents.checkpoint_store import thread_id
from mission_control.domain.record.entry_types import Content


async def verify_record_fence(fixture, session):
    unit = fixture.unit
    thread = thread_id(unit.run_id, unit.address, unit.attempt, session)
    scope = Scope(fixture.scope.tenant, unit.application)
    claimed, opened = asyncio.Event(), asyncio.Event()
    identity = "successor-reply"

    async def obsolete():
        old = fixture.recorder.sink(unit, session, provider="provider:deep_agents")
        await functions.claim_provider_session(fixture.pool, scope, thread, 1, 2)
        claimed.set()
        await opened.wait()
        with record_driver(thread, (1, 2)):
            await old.abandon_open("worker_lost")
            with pytest.raises(DriverSuperseded):
                await old.flush()

    async def successor():
        await claimed.wait()
        await functions.claim_provider_session(fixture.pool, scope, thread, 1, 3)
        current = fixture.recorder.sink(unit, session, provider="provider:deep_agents")
        with record_driver(thread, (1, 3)):
            await current.open(
                "message", (identity,), facts={"message_id": identity, "role": "agent"}
            )
            await current.flush()
        opened.set()
        return current

    async with asyncio.timeout(30):
        _, current = await asyncio.gather(obsolete(), successor())
    with record_driver(thread, (1, 3)):
        await current.close(
            "message", (identity,), facts={"chars": 7}, body=Content(b"current", "text/plain")
        )
        reply = await current.flush()
    assert [operation.outcome for operation in reply.ops] == ["closed"]
    (row,) = await fixture.entries(session)
    assert row.key == f"message:{identity}" and row.state == "closed" and row.reopened == 0
