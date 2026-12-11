"""Crash a disposable scheduler activity process after commit and before child dispatch."""

import argparse
import asyncio
import json
import os
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from temporalio import activity
from temporalio.worker import Worker
from tools.dev.stack import read_env_file

from mission_control.adapters.postgres.postgres_run_ledger import PostgresRunLedger
from mission_control.adapters.postgres.scope import AsyncpgLoginPool
from mission_control.adapters.temporal.runtime.activities.tick_activity import TickActivity
from mission_control.adapters.temporal.runtime.worker_composition import _deployment
from mission_control.adapters.temporal.temporal_client import TemporalClient
from mission_control.application.engine.tick import Tick
from mission_control.application.launch.launch_rows import LaunchScope
from mission_control.bootstrap.process_settings import read_settings
from mission_control.bootstrap.serving import build_object_storage
from mission_control.domain.engine.expressions import CelExpressionEvaluator
from mission_control.domain.engine.scheduler.scheduler import Scheduler
from mission_control.domain.engine.temporal_names import name_task_queue
from mission_control.domain.engine.unit_wire import TickInput, WorkList
from mission_control.domain.surface.edge_types import TenantId
from mission_control.release import RELEASE


async def probe(args):
    generated = Path("deployments/local/.generated")
    if (generated / "disposable-project").read_text().strip() != args.project:
        raise RuntimeError("Unexpected disposable installation")
    settings = read_settings("scheduler", read_env_file(generated / "local.env"))
    if settings.production:
        raise RuntimeError("Fault injection requires a disposable nonproduction installation")
    if args.receipt.exists():
        raise RuntimeError("A prior crash receipt already exists")
    args.receipt.parent.mkdir(parents=True, exist_ok=True)
    pool = AsyncpgLoginPool("mc_decider", settings.login_url("mc_decider"))
    temporal = TemporalClient(
        settings.text("MC_TEMPORAL_ADDRESS"), settings.text("MC_TEMPORAL_NAMESPACE"), 5
    )
    custody, _, close = build_object_storage("scheduler", settings, pool)
    ledger = PostgresRunLedger(pool)
    normal = TickActivity(
        Tick(
            ledger,
            Scheduler(CelExpressionEvaluator()),
            settings.installation,
            lambda: datetime.now(UTC),
            custody,
        )
    )

    @activity.defn(name="tick")
    async def run(inp: TickInput) -> WorkList:
        target = inp.run.run_id == args.run and (args.mode == "scope" or bool(inp.run.prefix))
        scope = LaunchScope(TenantId(inp.run.tenant), inp.run.application)
        previous = await ledger.tick_reply(scope, inp.tick_id) if target else None
        work = await normal.run(inp)
        matches = work.scopes if args.mode == "scope" else work.start
        if target and previous is None and matches:
            payload = {
                "tick_id": str(inp.tick_id),
                "run_id": str(inp.run.run_id),
                "scope": inp.run.prefix,
                "committed_at": datetime.now(UTC).isoformat(),
                "worker_pid": os.getpid(),
                "after_commit_before_temporal_reply": True,
                "mode": args.mode,
                "starts": [asdict(child) for child in matches],
            }
            with args.receipt.open("x", encoding="utf-8") as f:
                json.dump(payload, f, default=str, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os._exit(73)
        return work

    client = await temporal.wait_connected()
    worker = Worker(
        client,
        task_queue=name_task_queue(settings.installation, "scheduler"),
        deployment_config=_deployment(settings.installation, RELEASE),
        activities=[run],
    )
    try:
        async with worker:
            await asyncio.sleep(args.timeout)
        raise RuntimeError("No matching admission during the fault window")
    finally:
        await pool.close()
        await close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True)
    parser.add_argument("--run", required=True, type=UUID)
    parser.add_argument("--receipt", required=True, type=Path)
    parser.add_argument("--mode", choices=["member", "scope"], default="member")
    parser.add_argument("--timeout", type=int, default=600)
    asyncio.run(probe(parser.parse_args()))
