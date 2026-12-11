"""Interrupt one disposable planner or scope tick at its durable handoff."""

import argparse
import asyncio
import contextvars
import json
import os
import subprocess
import sys
import time
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from tools.dev.stack import read_env_file, restart, stop_process

from mission_control.adapters.postgres.postgres_run_ledger import PostgresRunLedger
from mission_control.adapters.postgres.scope import AsyncpgLoginPool
from mission_control.adapters.temporal.runtime.worker_composition import build_scheduler_worker
from mission_control.adapters.temporal.temporal_client import TemporalClient
from mission_control.application.engine.tick import Tick
from mission_control.application.launch.launch_rows import LaunchScope
from mission_control.bootstrap.process_settings import read_settings
from mission_control.bootstrap.serving import build_object_storage
from mission_control.domain.engine.compiler.compile_types import Address
from mission_control.domain.engine.expressions import CelExpressionEvaluator
from mission_control.domain.engine.scheduler.scheduler import Scheduler
from mission_control.domain.engine.unit_wire import TickInput
from mission_control.domain.surface.edge_types import TenantId
from mission_control.release import RELEASE

PROJECT = "3d0c8fe2-953b-4a7f-be21-96f956aec77a"
TERMINATED = 73


def installation():
    generated = Path("deployments/local/.generated")
    if (generated / "disposable-project").read_text().strip() != PROJECT:
        raise ValueError("Unexpected disposable project")
    cfg = read_settings("scheduler", read_env_file(generated / "local.env"))
    if cfg.production:
        raise ValueError("This fault requires a disposable nonproduction project")
    return cfg


def durable(path, value):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, default=str, indent=2)
        stream.flush()
        os.fsync(stream.fileno())


async def probe(run_id, folder, mode):
    cfg = installation()
    pool = AsyncpgLoginPool("mc_decider", cfg.login_url("mc_decider"))
    ledger = PostgresRunLedger(pool)
    objects, _, close_storage = build_object_storage("scheduler", cfg, pool)
    target = contextvars.ContextVar("planned_tick", default=None)

    class ObservedCustody:
        get = objects.get

        async def put(self, tenant, data, media_type):
            digest = await objects.put(tenant, data, media_type)
            inp = target.get()
            if inp and media_type == "application/json":
                value = json.loads(data)
                if (
                    isinstance(value, dict)
                    and value.get("order") == ["installed/write"]
                    and "stages" in value
                ):
                    scope = LaunchScope(TenantId(inp.run.tenant), inp.run.application)
                    state = await ledger.load_state(scope, run_id, inp.run.prefix)
                    host = state.units[Address("installed")]
                    assert host.expansion is None and Address("installed/write") not in state.units
                    assert await ledger.tick_reply(scope, inp.tick_id) is None
                    assert data == await objects.get(tenant, digest)
                    durable(
                        folder / "after-put.json",
                        {
                            "run": run_id,
                            "tenant": inp.run.tenant,
                            "application": inp.run.application,
                            "tick_id": inp.tick_id,
                            "scope": inp.run.prefix,
                            "at": datetime.now(UTC),
                            "pid": os.getpid(),
                            "position": state.position,
                            "installed_product": digest,
                            "product_hash": value["hash"],
                            "host_configuration": host.configuration_hash,
                            "source": asdict(state.accepted_heads[Address("planner"), "fragment"]),
                            "host_expansion": host.expansion,
                            "inner_units": 0,
                            "tick_reply": None,
                        },
                    )
                    os._exit(TERMINATED)
            return digest

    class ObservedTick(Tick):
        async def run(self, inp: TickInput):
            token = target.set(inp if inp.run.run_id == run_id else None)
            try:
                work = await super().run(inp)
                if mode == "scope" and inp.run.run_id == run_id and work.scopes:
                    scope = LaunchScope(TenantId(inp.run.tenant), inp.run.application)
                    saved = await ledger.tick_reply(scope, inp.tick_id)
                    state = await ledger.load_state(scope, run_id, inp.run.prefix)
                    assert saved and tuple(saved.scopes) == tuple(s.prefix for s in work.scopes)
                    members = [u for u in state.units.values() if u.parent == "fan"]
                    assert len(members) == 3 and all(u.attempt == 0 for u in members)
                    durable(
                        folder / "scope-committed.json",
                        {
                            "run": run_id,
                            "tenant": inp.run.tenant,
                            "application": inp.run.application,
                            "tick_id": inp.tick_id,
                            "scopes": saved.scopes,
                            "members": {u.address: u.attempt for u in members},
                            "at": datetime.now(UTC),
                            "pid": os.getpid(),
                        },
                    )
                    os._exit(TERMINATED)
                return work
            finally:
                target.reset(token)

    tick = ObservedTick(
        ledger,
        Scheduler(CelExpressionEvaluator()),
        cfg.installation,
        lambda: datetime.now(UTC),
        ObservedCustody(),
    )
    tc = TemporalClient(cfg.text("MC_TEMPORAL_ADDRESS"), cfg.text("MC_TEMPORAL_NAMESPACE"), 5)
    worker = build_scheduler_worker(await tc.wait_connected(), cfg.installation, RELEASE, tick)
    try:
        async with worker:
            durable(
                folder / "fault-worker-ready.json",
                {"run": run_id, "pid": os.getpid(), "project": PROJECT},
            )
            await asyncio.sleep(120)
    finally:
        await pool.close()
        await close_storage()


def start_through_fault(run_id, folder, start, mode="fragment"):
    installation()
    child = subprocess.Popen(
        [sys.executable, __file__, "--run", str(run_id), "--folder", str(folder), "--mode", mode]
    )
    swapped = False
    try:
        deadline = time.monotonic() + 45
        while not (folder / "fault-worker-ready.json").exists():
            if child.poll() is not None or time.monotonic() >= deadline:
                raise RuntimeError("Fault worker did not become ready")
            time.sleep(0.1)
        swapped = True
        stop_process("scheduler")
        start()
        marker = "after-put.json" if mode == "fragment" else "scope-committed.json"
        if child.wait(timeout=110) != TERMINATED or not (folder / marker).exists():
            raise RuntimeError("The named tick did not exit at the requested durable handoff")
    finally:
        if child.poll() is None:
            child.terminate()
            child.wait(timeout=10)
        if swapped and restart("scheduler", []) != 0:
            raise RuntimeError("Normal scheduler restart failed")


async def verify(run_id, folder):
    cfg = installation()
    pool = AsyncpgLoginPool("mc_decider", cfg.login_url("mc_decider"))
    ledger = PostgresRunLedger(pool)
    crash = json.loads((folder / "after-put.json").read_bytes())
    try:
        scope = LaunchScope(TenantId(UUID(crash["tenant"])), crash["application"])
        state = await ledger.load_state(scope, run_id, "")
        host = state.units["installed"]
        replay = await ledger.tick_reply(scope, UUID(crash["tick_id"]))
        assert (
            replay is not None and host.expansion["installed_product"] == crash["installed_product"]
        )
        assert host.expansion["product_hash"] == crash["product_hash"]
        assert host.expansion["fragment"]["revision_id"] == crash["source"]["revision_id"]
        children = [u for u in state.units.values() if u.parent == "installed"]
        assert (
            len(children) == 1
            and children[0].address == "installed/write"
            and children[0].attempt == 1
        )
        assert children[0].status == "accepted" and state.run_result == "completed"
        durable(
            folder / "fault-recovery.json",
            {
                "tick": crash["tick_id"],
                "returned": asdict(replay),
                "host": host.address,
                "product": host.expansion["installed_product"],
                "source": host.expansion["fragment"],
                "inner_attempts": [
                    {"address": u.address, "attempt": u.attempt, "status": u.status}
                    for u in children
                ],
            },
        )
    finally:
        await pool.close()


async def verify_scope(run_id, folder):
    from mission_control.domain.engine.temporal_names import (
        derive_run_workflow_id,
        derive_scope_workflow_id,
    )

    cfg = installation()
    crash = json.loads((folder / "scope-committed.json").read_bytes())
    tc = TemporalClient(cfg.text("MC_TEMPORAL_ADDRESS"), cfg.text("MC_TEMPORAL_NAMESPACE"), 5)
    temporal = await tc.wait_connected()
    root = derive_run_workflow_id(cfg.installation, crash["application"], run_id)
    scope = derive_scope_workflow_id(root, crash["scopes"][0])
    history = await temporal.get_workflow_handle(root).fetch_history()
    requests = [
        e.event_id
        for e in history.events
        if e.start_child_workflow_execution_initiated_event_attributes.workflow_id == scope
    ]
    starts = [
        e.event_id
        for e in history.events
        if e.child_workflow_execution_started_event_attributes.workflow_execution.workflow_id
        == scope
    ]
    duplicate_refusals = [
        e.event_id
        for e in history.events
        if e.start_child_workflow_execution_failed_event_attributes.workflow_id == scope
    ]
    assert len(starts) == 1
    assert len(requests) == len(starts) + len(duplicate_refusals)
    inner_history = await temporal.get_workflow_handle(scope).fetch_history()
    member_starts = [
        e.child_workflow_execution_started_event_attributes.workflow_execution.workflow_id
        for e in inner_history.events
        if e.HasField("child_workflow_execution_started_event_attributes")
    ]
    assert sorted(member_starts) == sorted(f"{scope}/{a}/attempt:1" for a in crash["members"])
    durable(
        folder / "scope-recovery.json",
        {
            "tick": crash["tick_id"],
            "committed": crash["scopes"],
            "start_requests": requests,
            "duplicate_refusals": duplicate_refusals,
            "temporal_start_events": starts,
            "scope_id": scope,
            "member_workflow_starts": member_starts,
        },
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True, type=UUID)
    parser.add_argument("--folder", required=True, type=Path)
    parser.add_argument("--mode", choices=["fragment", "scope"], default="fragment")
    args = parser.parse_args()
    asyncio.run(probe(args.run, args.folder, args.mode))
