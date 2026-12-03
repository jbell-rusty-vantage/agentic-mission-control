"""Exercise the two independent periodic tasks on a held real Deep Agents stream."""

import asyncio

import pytest
from tests.conformance.providers.test_scripted_submission import case, drive, submit

from mission_control.adapters.providers.deep_agents import model_factory as model_factory_module
from mission_control.adapters.providers.deep_agents.model_factory import ModelSettings


@pytest.mark.parametrize("hold", ["after_model", "after_run"])
async def test_heartbeat_while_flush_is_blocked_or_suspended(tmp_path, monkeypatch, hold):
    monkeypatch.setattr(model_factory_module, "SETTINGS", ModelSettings(hold_dir=str(tmp_path)))
    fixture = case([{**submit(), "hold": {"at": hold, "name": "boundary"}}])
    reached = tmp_path / "boundary.reached"
    release = tmp_path / "boundary.release"
    beat = asyncio.Event()
    flush_entered = asyncio.Event()
    unblock = asyncio.Event()
    original_flush = fixture.ctx.record.flush

    async def delayed_flush():
        if reached.exists() and not release.exists():
            flush_entered.set()
            await unblock.wait()
        return await original_flush()

    fixture.ctx.beat = lambda point: beat.set()
    fixture.ctx.record.flush = delayed_flush
    running = asyncio.create_task(drive(fixture))
    try:
        async with asyncio.timeout(25):
            while not reached.exists():
                if running.done():
                    running.result()
                await asyncio.sleep(0.05)
            if hold == "after_model":
                await flush_entered.wait()
            await beat.wait()
            assert not running.done()
            assert flush_entered.is_set() == (hold == "after_model")
    finally:
        release.touch()
        unblock.set()
        _, result = await asyncio.wait_for(running, 20)
    assert result.kind == "ended" and result.end == "complete"
