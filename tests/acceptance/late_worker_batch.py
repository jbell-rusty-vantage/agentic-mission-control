"""07 §9.7 through the two workers' actual record sinks and PostgreSQL claims."""

from unittest.mock import patch

import pytest

from mission_control.adapters.postgres.wrappers import functions
from mission_control.adapters.providers.deep_agents.checkpoint_store import thread_id
from mission_control.application.ports.faults import StoreUnavailable
from mission_control.domain.record.entry_types import Content


async def verify_late_batches(fixture, session):
    unit = fixture.unit
    thread = thread_id(unit.run_id, unit.address, unit.attempt, session)
    old = fixture.recorder.sink(unit, session, provider="provider:deep_agents")
    new = fixture.recorder.sink(unit, session, provider="provider:deep_agents")
    old.batch.owner, new.batch.owner = (thread, (1, 1)), (thread, (1, 2))

    async def open_key(sink, key):
        await sink.open("message", (key,), facts={"role": "agent", "message_id": key})

    async def close_key(sink, key, text):
        await sink.close(
            "message", (key,), facts={"chars": len(text)}, body=Content(text.encode(), "text/plain")
        )

    async def lose_reply(sink):
        port = fixture.recorder.port
        append = port.append_entries
        replies = []

        async def commit(*args, **kwargs):
            replies.append(await append(*args, **kwargs))
            raise StoreUnavailable("database")

        with patch.object(port, "append_entries", commit), pytest.raises(StoreUnavailable):
            await sink.flush()
        return replies[0]

    for key in ("will-close", "will-abandon"):
        await open_key(old, key)
    await old.flush()
    await old.abandon_open("worker_lost")
    for key in ("will-close", "will-abandon", "late-reopen"):
        await open_key(old, key)
    await old.flush()
    assert old.batch.reopened["message:will-close"] == 1

    # This committed while the old driver still held the claim, but its reply was lost.
    await open_key(old, "committed")
    await close_key(old, "committed", "original")
    original = await lose_reply(old)
    await new.abandon_open("worker_lost")
    for key in ("will-close", "will-abandon", "successor-only"):
        await open_key(new, key)
    await new.flush()
    assert new.batch.reopened["message:will-close"] == 2
    assert await old.flush() == original

    # The old driver wins the open race after abandon_open. A later active open
    # repeats the same count on both a reopened key and a previously unseen key.
    for key in ("late-reopen", "late-insert"):
        await open_key(old, key)
    old_open = await old.flush()
    assert [op.outcome for op in old_open.ops] == ["reopened", "inserted"]
    for key in ("late-reopen", "late-insert"):
        await open_key(new, key)
    new_open = await new.flush()
    assert [op.outcome for op in new_open.ops] == ["repeat", "repeat"]
    assert [entry.reopened for entry in new_open.entries] == [
        entry.reopened for entry in old_open.entries
    ]
    await close_key(old, "late-reopen", "old")
    await old.abandon("message", ("late-insert",), "interrupted")
    assert [op.outcome for op in (await old.flush()).ops] == ["stale", "stale"]

    for key in ("will-close", "will-abandon", "successor-only", "new-key"):
        await open_key(old, key)
        if key == "will-abandon":
            await old.abandon("message", (key,), "interrupted")
        else:
            await close_key(old, key, "old")
    late = await lose_reply(old)
    assert [op.outcome for op in late.ops] == [
        "repeat",
        "stale",
        "repeat",
        "stale",
        "repeat",
        "stale",
        "inserted",
        "closed",
    ]
    assert await old.flush() == late
    # A late repeat must not teach the old sink a successor-owned generation.
    await close_key(old, "will-close", "old again")
    assert [op.outcome for op in (await old.flush()).ops] == ["stale"]
    # Delivery failed before SQL could create a receipt. Meanwhile the successor
    # opens this previously absent key. Its generation zero belongs to the successor.
    await open_key(old, "delivery-race")
    await close_key(old, "delivery-race", "undelivered")
    with (
        patch.object(functions, "append_entries", side_effect=StoreUnavailable("database")),
        pytest.raises(StoreUnavailable),
    ):
        await old.flush()
    await open_key(new, "delivery-race")
    await new.flush()
    retry = await old.flush()
    assert [op.outcome for op in retry.ops] == ["repeat", "stale"]
    for key in (
        "will-close",
        "will-abandon",
        "successor-only",
        "delivery-race",
        "late-reopen",
        "late-insert",
    ):
        await close_key(new, key, "successor")
    assert [op.outcome for op in (await new.flush()).ops] == ["closed"] * 6
    rows = {row.key: row for row in await fixture.entries(session)}
    for key, count in (
        ("will-close", 2),
        ("will-abandon", 2),
        ("successor-only", 0),
        ("delivery-race", 0),
        ("late-insert", 0),
        ("late-reopen", 1),
    ):
        row = rows[f"message:{key}"]
        assert (row.state, row.reopened, row.inline) == ("closed", count, b"successor")
    assert rows["message:new-key"].inline == b"old"
    assert rows["message:committed"].inline == b"original"
