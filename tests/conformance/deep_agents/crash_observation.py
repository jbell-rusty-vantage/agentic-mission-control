"""Observe a crash walk's real worker at its graph boundaries, including the last pre-kill event."""

import asyncio
import json
import os
from contextlib import contextmanager, nullcontext
from pathlib import Path
from unittest.mock import patch

from tests.conformance.deep_agents.cell_evidence import SessionRecording


@contextmanager
def observe_worker(folder):
    # Only the two disposable work processes launched for this case load the observer.
    startup = folder / "observer"
    startup.mkdir()
    (startup / "sitecustomize.py").write_text(
        "import os, sys\n"
        "if 'MC_HOLD_DIR' in os.environ and "
        "'mission_control.bootstrap.work_process' in sys.orig_argv:\n"
        "    from tests.conformance.deep_agents.crash_observation import install\n"
        "    install()\n",
        encoding="utf-8",
    )
    paths = [str(startup), str(Path(__file__).resolve().parents[3])]
    inherited = os.environ.get("PYTHONPATH")
    if inherited:
        paths.append(inherited)
    os.environ["PYTHONPATH"] = os.pathsep.join(paths)
    try:
        yield
    finally:
        if inherited is None:
            del os.environ["PYTHONPATH"]
        else:
            os.environ["PYTHONPATH"] = inherited


def install():
    from mission_control.adapters.providers.deep_agents import adapter, drive, script_hold
    from mission_control.adapters.providers.deep_agents.kernel import submit

    folder = Path(os.environ["MC_HOLD_DIR"])
    original_drive, original_classify = adapter.drive, drive.classify
    original_hold = script_hold.wait_for_hold

    async def observing_drive(custody, ref, spec, ctx):
        if ref.unit.address != "scan":
            return await original_drive(custody, ref, spec, ctx)
        recording = SessionRecording()
        path = folder / f"execution-{ctx.driver[0]}-{ctx.driver[1]}.json"
        state = {
            "stream_parts": recording.parts,
            "model_requests": recording.requests,
            "model_replies": recording.replies,
        }

        def write():
            path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")

        async def classify(*args, **kwargs):
            klass, point = await original_classify(*args, **kwargs)
            state["class"] = klass
            state["point"] = point.handle if point else None
            return klass, point

        buffered = []
        gather = ctx.record.batch.gather

        async def hold_tool_close(ops):
            # A stalled recorder can leave the tool close in memory while other rows and
            # package checkpoints commit. Hand that exact operation back at the final hold.
            immediate = []
            for op in ops:
                if op["op"] == "close" and op.get("kind") == "tool_call":
                    buffered.append(op)
                else:
                    immediate.append(op)
            if immediate:
                await gather(immediate)

        async def at_hold(directory, hold, at, tool=None):
            if hold and hold.at == at and hold.tool == tool:
                if buffered and at == "after_run":
                    state["buffered_tool_closes"] = [op["key"] for op in buffered]
                    await gather(buffered)
                    buffered.clear()
                await asyncio.to_thread(write)
            await original_hold(directory, hold, at, tool)

        with (
            recording.observe(),
            patch.object(ctx.record.batch, "gather", hold_tool_close)
            if ctx.driver == (1, 1) and (folder / "delay-tool-close").exists()
            else nullcontext(),
            patch.object(drive, "classify", classify),
            patch.object(drive, "wait_for_hold", at_hold),
            patch.object(script_hold, "wait_for_hold", at_hold),
            patch.object(submit, "wait_for_hold", at_hold),
        ):
            result = await original_drive(custody, ref, spec, ctx)
            await asyncio.to_thread(write)
            return result

    adapter.drive = observing_drive
