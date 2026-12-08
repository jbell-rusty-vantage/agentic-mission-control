"""Run the direct-port qualification cases inside an admitted unit's real work process."""

import asyncio
import json
import os
import socket
import subprocess
import sys
import traceback
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from temporalio import activity
from temporalio.client import Client
from tests.conformance.deep_agents.adapter.two_drivers_evidence import run_two_drivers
from tests.conformance.deep_agents.case_sets import run_case_sets
from tests.conformance.deep_agents.record_fixture import RealProvider
from tests.conformance.deep_agents.return_structured.repeated_activity import (
    SUBMISSION_COMMITTED,
    repeated_activity,
)
from tests.conformance.deep_agents.session_refusals import _admit

from mission_control.adapters.postgres.postgres_run_ledger import PostgresRunLedger
from mission_control.adapters.postgres.scope import AsyncpgLoginPool
from mission_control.adapters.providers.deep_agents.adapter import DeepAgentsAdapter
from mission_control.adapters.temporal.runtime.workflows.agent_unit import AgentUnitWorkflow
from mission_control.application.engine.session_activities import SessionDriveContext
from mission_control.application.engine.session_collaborators import (
    EntrySubmitDesk,
    FixedWindowKeeper,
)
from mission_control.application.engine.tick import Tick
from mission_control.domain.engine.expressions import CelExpressionEvaluator
from mission_control.domain.engine.scheduler.scheduler import Scheduler
from mission_control.domain.engine.temporal_names import derive_unit_workflow_id, name_task_queue


@dataclass
class WorkerProvider(RealProvider):
    outer: SessionDriveContext
    repeated_submission: dict

    def context(self, cfg, session):
        context = replace(
            self.outer,
            driver=(1, 1),
            record=self.recorder.sink(self.unit, session, provider=self.adapter.pin.provider),
            outputs=EntrySubmitDesk(cfg, self.outer.outputs.submitted),
            keeper=FixedWindowKeeper(),
        )
        context.cancelled = self.outer.cancelled
        return context


def observe_driver(receipt, record, transfer_only=False):
    """Run the suite in the context of the first production drive."""
    original = DeepAgentsAdapter.drive

    async def qualify(adapter, ref, spec, ctx):
        DeepAgentsAdapter.drive = original
        assert activity.info().activity_type == "drive_session"
        result, submission = await repeated_activity(original, adapter, ref, spec, ctx, receipt)
        recorder = ctx.record.recorder
        fixture = WorkerProvider(
            ref.unit,
            adapter.store.pool,
            ctx.record.batch.scope,
            adapter,
            recorder,
            adapter.custody,
            ctx,
            submission,
        )
        try:
            (saved,) = [
                r for r in await fixture.entries(ref.session) if r.kind == "output_submitted"
            ]
            assert (saved.key, saved.body.hash) == (
                submission["entry_key"],
                submission["output_hash"],
            )
            submission["output_entries"] = 1
            cells = await run_case_sets(fixture, 12800, record=record, transfer_only=transfer_only)
            if not transfer_only:
                await run_two_drivers(
                    fixture,
                    12960,
                    record=record is True or bool(record and "two_drivers" in record),
                )
                cells.append("two_drivers")
            receipt.write_text(
                json.dumps(
                    {
                        "pid": os.getpid(),
                        "parent": os.getppid(),
                        "first_worker": json.loads(
                            receipt.with_suffix(".submitted.json").read_bytes()
                        )["pid"],
                        "activity": activity.info().activity_id,
                        "run": str(ref.unit.run_id),
                        "cells": cells,
                        "repeated_submission": submission,
                    }
                ),
                encoding="utf-8",
            )
        except Exception:
            traceback.print_exc()
            raise
        return result

    DeepAgentsAdapter.drive = qualify


async def verify_worker_cells(walk, fixture, *, record=False, transfer_only=False):
    env = walk.env
    client = await Client.connect(
        env["MC_TEMPORAL_ADDRESS"], namespace=env["MC_TEMPORAL_NAMESPACE"]
    )
    api = AsyncpgLoginPool("mc_api", env["MC_DATABASE_URL_API"])
    decider = AsyncpgLoginPool("mc_decider", env["MC_DATABASE_URL_DECIDER"])
    try:
        tick = Tick(
            PostgresRunLedger(decider),
            Scheduler(CelExpressionEvaluator()),
            env["MC_INSTALLATION"],
            lambda: datetime.now(UTC),
        )
        start = await _admit(walk, fixture, api, tick)
    finally:
        await api.close()
        await decider.close()
    installation = "qual-" + uuid4().hex[:16]
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        bind = f"127.0.0.1:{reservation.getsockname()[1]}"
    with TemporaryDirectory() as directory:
        receipt = Path(directory) / "qualified.json"
        log_path = Path(directory) / "work.log"
        with log_path.open("wb") as log:

            async def start_worker():
                return await asyncio.create_subprocess_exec(
                    sys.executable,
                    "-m",
                    __name__,
                    str(receipt),
                    *(["--transfer"] if transfer_only else []),
                    *(["--record"] if record else []),
                    *(record if isinstance(record, tuple) else ()),
                    env={
                        **os.environ,
                        **env,
                        "MC_INSTALLATION": installation,
                        "MC_WORK_HEALTH_BIND": bind,
                    },
                    stdout=log,
                    stderr=log,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )

            process = await start_worker()
            restarted = False
            try:
                handle = await client.start_workflow(
                    AgentUnitWorkflow.run,
                    args=[start, None],
                    id=derive_unit_workflow_id(
                        start.scope_workflow_id, start.unit.address, start.unit.attempt
                    ),
                    task_queue=name_task_queue(installation, "agent"),
                )
                async with asyncio.TaskGroup() as tasks:
                    result = tasks.create_task(handle.result())
                    try:
                        async with asyncio.timeout(240):
                            while not result.done():
                                if process.returncode == SUBMISSION_COMMITTED and not restarted:
                                    assert receipt.with_suffix(".submitted.json").is_file()
                                    process = await start_worker()
                                    restarted = True
                                if process.returncode is not None:
                                    raise AssertionError("Qualification worker exited early")
                                await asyncio.sleep(0.5)
                    except (AssertionError, TimeoutError) as error:
                        await handle.terminate(reason="Qualification worker did not finish")
                        error.add_note(log_path.read_text(encoding="utf-8", errors="replace"))
                        raise
                assert restarted and receipt.is_file(), log_path.read_text(
                    encoding="utf-8", errors="replace"
                )
                report = json.loads(receipt.read_bytes())
                assert process.pid in (report["pid"], report["parent"])
                assert report["run"] == str(start.unit.run_id)
                print("Provider suites passed on work process", report, flush=True)
                return report["cells"]
            finally:
                if process.returncode is None:
                    if os.name == "nt":
                        await asyncio.to_thread(
                            subprocess.run,
                            ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                            check=True,
                            capture_output=True,
                        )
                    else:
                        process.terminate()
                try:
                    await asyncio.wait_for(process.wait(), 10)
                except TimeoutError:
                    process.kill()
                    await process.wait()


if __name__ == "__main__":
    from mission_control.bootstrap.work_process import main

    observe_driver(
        Path(sys.argv[1]),
        tuple(a for a in sys.argv[2:] if not a.startswith("--")) or "--record" in sys.argv[2:],
        "--transfer" in sys.argv[2:],
    )
    sys.exit(main())
