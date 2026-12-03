"""Inspect crash recovery through the run record and the pinned Temporal execution."""

import asyncio
import json
import os
import time
from dataclasses import asdict
from pathlib import Path
from uuid import UUID

import yaml
from temporalio.client import Client
from tests.acceptance.test_01_architecture import run_dev
from tests.acceptance.test_04_launch import database

from mission_control.adapters.postgres.scope import AsyncpgLoginPool, Scope
from mission_control.adapters.postgres.wrappers import reads
from mission_control.domain.engine.journal_reducer import JournalRow, reduce
from mission_control.domain.surface.edge_types import TenantId


def restart_worker(name, *options):
    done = run_dev("restart", name, *options)
    assert done.returncode == 0, done.stderr


def starts(connection, run, stage):
    return [
        row
        for row in connection.execute(
            "SELECT started_at,woke,tick_id,work FROM mission_control.tick_record "
            "WHERE run_id=%s ORDER BY started_at",
            (run,),
        ).fetchall()
        if any(start[0] == stage for start in row[3]["start"])
    ]


def await_start(connection, run, stage, count, seconds, interval):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        rows = starts(connection, run, stage)
        if len(rows) >= count:
            return rows
        time.sleep(interval)
    raise AssertionError(f"{stage} in {run} had fewer than {count} start listings")


async def connect_run(walk, run):
    tenant = yaml.safe_load(
        await asyncio.to_thread(Path(walk.env["MC_INSTALLATION_FILE"]).read_bytes)
    )["tenant"]
    client = await Client.connect(
        walk.env["MC_TEMPORAL_ADDRESS"], namespace=walk.env["MC_TEMPORAL_NAMESPACE"]
    )
    identity = f"mc/{walk.env['MC_INSTALLATION']}/{tenant['application']}/run/{run}"
    return client, identity


async def history(walk, run, label=None):
    client, identity = await connect_run(walk, run)
    handle = client.get_workflow_handle(identity)
    await asyncio.wait_for(handle.result(), timeout=60)
    recorded = await handle.fetch_history()
    folder = os.environ.get("MC_RECORD_RUN_HISTORIES")
    if folder and label:
        await asyncio.to_thread(Path(folder).mkdir, parents=True, exist_ok=True)
        await asyncio.to_thread(
            (Path(folder) / f"{label}.json").write_text,
            json.dumps({"workflow_id": identity, "history": recorded.to_json_dict()}, indent=2)
            + "\n",
            encoding="utf-8",
        )
    return recorded


async def executions(client, identity, expected):
    for _ in range(80):
        rows = [row async for row in client.list_workflows(query=f"WorkflowId = '{identity}'")]
        if len(rows) == len(expected) and sorted(row.status.name for row in rows) == sorted(
            expected
        ):
            return rows
        await asyncio.sleep(0.25)
    raise AssertionError(f"{identity} expected {expected}, saw {[r.status for r in rows]}")


def attempt_row(walk, run, address):
    with database(walk.env) as connection:
        return connection.execute(
            "SELECT attempt,settlement,settled_by,settled_at,decided_at "
            "FROM mission_control.unit_attempt WHERE run_id=%s AND address=%s ORDER BY attempt",
            (run, address),
        ).fetchall()


async def verify_projections(env, run_ids):
    tenant = yaml.safe_load(await asyncio.to_thread(Path(env["MC_INSTALLATION_FILE"]).read_bytes))[
        "tenant"
    ]
    scope = Scope(TenantId(UUID(tenant["id"])), tenant["application"])
    pool = AsyncpgLoginPool("mc_api", env["MC_DATABASE_URL_API"])
    try:
        for run in run_ids:
            journal = await reads.run_journal_rows(pool, scope, run)
            positions = [row.position for row in journal]
            assert positions and None not in positions and positions == sorted(set(positions))
            projected = reduce([JournalRow(**asdict(row)) for row in journal])
            (stored,) = await reads.run_projection(pool, scope, run)
            assert [asdict(projected.units[key]) for key in sorted(projected.units)] == stored.units
            assert projected.edge_outcomes == {
                (r["upstream"], r["consumer"], r["form"]): r["outcome"]
                for r in stored.edge_outcomes
            }
            assert projected.facts == {
                (r["address"], r["name"]): tuple(r["value"])
                if isinstance(r["value"], list)
                else r["value"]
                for r in stored.facts
            }
            assert projected.accepted_heads == {
                (r["address"], r["output"]): r["hash"] for r in stored.accepted_heads
            }
            assert (projected.result, projected.accepted) == (stored.result, stored.accepted)
    finally:
        await pool.close()
