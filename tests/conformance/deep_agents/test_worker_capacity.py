import asyncio
from types import SimpleNamespace

import pytest

from mission_control.adapters.temporal.runtime import capacity_reporter as capacity


async def test_capacity_changes_during_reports_and_parent_waits_are_published():
    slots = capacity.RunningActivities(2)
    reports = asyncio.Queue()
    unblock = asyncio.Event()

    async def report(process, queue, total, free):
        assert (process, queue, total) == ("fixture", "agent", 2)
        reports.put_nowait(free)
        await unblock.wait()

    async def next_free():
        return await asyncio.wait_for(reports.get(), 2)

    ledger = SimpleNamespace(report_capacity=report)
    reporter = capacity.CapacityReporter(ledger, "fixture", 2, slots)
    task = asyncio.create_task(reporter.run_forever())
    try:
        assert await next_free() == 2
        async with slots.drive_slot():
            async with slots.drive_slot():
                unblock.set()
                assert await next_free() == 0
                async with slots.tool_slot(waiting=True):
                    assert await next_free() == 1
                assert await next_free() == 0
        assert await next_free() == 2
    finally:
        unblock.set()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert reports.get_nowait() == 0
    assert reports.empty()


async def test_pending_drives_keep_the_checkpoint_and_release_cancelled_slots(monkeypatch):
    slots = capacity.RunningActivities(2)
    checkpoint = {"checkpoint": "previous-attempt"}
    monkeypatch.setattr(
        capacity.activity, "info", lambda: SimpleNamespace(heartbeat_details=[checkpoint])
    )
    beats = []
    monkeypatch.setattr(capacity.activity, "heartbeat", lambda *values: beats.append(values))
    release = asyncio.Event()
    filled = asyncio.Event()
    started = []
    counts = []

    async def drive(index):
        async with slots.drive_slot():
            started.append(index)
            counts.append(slots.count_running())
            if len(started) == 2:
                filled.set()
            await release.wait()

    tasks = [asyncio.create_task(drive(index)) for index in range(8)]
    await asyncio.wait_for(filled.wait(), 2)
    await asyncio.sleep(0)
    assert started == [0, 1] and beats == [(checkpoint,)] * 6
    tasks[2].cancel()
    with pytest.raises(asyncio.CancelledError):
        await tasks[2]
    tasks[0].cancel()
    with pytest.raises(asyncio.CancelledError):
        await tasks[0]
    release.set()
    await asyncio.gather(tasks[1], *tasks[3:])
    assert started == [0, 1, 3, 4, 5, 6, 7]
    assert max(counts) == 2 and slots.count_running() == 0


async def test_one_permit_can_pass_between_parent_tools_and_child_exchanges(monkeypatch):
    slots = capacity.RunningActivities(1)
    monkeypatch.setattr(capacity.activity, "info", lambda: SimpleNamespace(heartbeat_details=[]))
    monkeypatch.setattr(capacity.activity, "heartbeat", lambda *args: None)
    ordering = []
    question = asyncio.Event()
    finish_other_tool = asyncio.Event()

    async def child_exchange():
        async with slots.drive_slot():
            ordering.append("child asks back")
            assert slots.count_running() == 1
        question.set()

    async def other_tool():
        async with slots.tool_slot(waiting=False):
            ordering.append("other tool begins")
            await finish_other_tool.wait()
            ordering.append("other tool ends")

    async def wait_tool():
        async with slots.tool_slot(waiting=True):
            await question.wait()
        ordering.append("parent resumes with permit")
        assert slots.count_running() == 1

    async with slots.drive_slot():
        child = asyncio.create_task(child_exchange())
        other = asyncio.create_task(other_tool())
        await asyncio.sleep(0)
        wait = asyncio.create_task(wait_tool())
        await asyncio.sleep(0)
        assert ordering == ["other tool begins"]
        finish_other_tool.set()
        await asyncio.wait_for(asyncio.gather(child, other, wait), 2)
        assert ordering == [
            "other tool begins",
            "other tool ends",
            "child asks back",
            "parent resumes with permit",
        ]
    assert slots.count_running() == 0
