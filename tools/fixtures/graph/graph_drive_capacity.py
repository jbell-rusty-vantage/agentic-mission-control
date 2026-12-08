"""Measure prepared sessions, dispatched activities and work-process drive bodies independently."""

import argparse
import asyncio
import json
import re
from pathlib import Path

from temporalio.client import Client
from tools.fixtures.graph.graph_session import ROOT, save
from tools.fixtures.graph.provision_catalog_fixture import require

from mission_control_db_contract.disposable import read_env_file

INTERVAL = re.compile(
    r"drive_interval pid=(\d+) start_ns=(\d+) end_ns=(\d+) workflow=(\S+) activity=(\S+)"
)


def peak(intervals):
    events = sorted(
        (stamp, change, identity)
        for identity, start, end in intervals
        for stamp, change in ((start, 1), (end, -1))
    )
    live, witness = set(), []
    for _, change, identity in events:
        if change == 1:
            live.add(identity)
        else:
            live.remove(identity)
        if len(live) > len(witness):
            witness = sorted(live)
    return {"peak": len(witness), "witness": witness}


async def drive_dispatches(run):
    env = read_env_file(ROOT / "deployments/local/.generated/local.env")
    client = await Client.connect(
        env["MC_TEMPORAL_ADDRESS"], namespace=env["MC_TEMPORAL_NAMESPACE"]
    )
    query = f"McRun = '{run}' AND McKind = 'agent'"
    units = [entry async for entry in client.list_workflows(query)]
    limit = asyncio.Semaphore(6)

    async def read(unit):
        async with limit:
            handle = client.get_workflow_handle(unit.id, run_id=unit.run_id)
            history = await handle.fetch_history()
        schedules = set()
        starts = {}
        result = []
        for event in history.events:
            stamp = event.event_time.ToNanoseconds()
            if event.HasField("activity_task_scheduled_event_attributes"):
                scheduled = event.activity_task_scheduled_event_attributes
                if scheduled.activity_type.name == "drive_session":
                    schedules.add(event.event_id)
            elif event.HasField("activity_task_started_event_attributes"):
                scheduled_id = event.activity_task_started_event_attributes.scheduled_event_id
                if scheduled_id in schedules:
                    starts[scheduled_id] = stamp
            elif event.HasField("activity_task_completed_event_attributes"):
                scheduled_id = event.activity_task_completed_event_attributes.scheduled_event_id
                if scheduled_id in starts:
                    result.append((unit.id + "#" + str(scheduled_id), starts[scheduled_id], stamp))
        require(result, "Missing completed drive activity in " + unit.id)
        return result

    return [row for group in await asyncio.gather(*(read(unit) for unit in units)) for row in group]


def measured(readback, log_path):
    run = readback["run"]
    records = []
    with log_path.open(encoding="utf-8", errors="replace") as logs:
        for line in logs:
            match = INTERVAL.search(line)
            if match:
                pid, start, end, unit, activity = match.groups()
                records.append((pid, unit + "#" + activity, int(start), int(end)))
    target = [r for r in records if "/" + run + "/" in r[1]]
    require(
        len(target) == readback["agent_attempts"], "Drive log coverage differs from public units"
    )
    require(len({r[0] for r in target}) == 1, "Expected one physical work process")
    lower = min(r[2] for r in target)
    upper = max(r[3] for r in target)
    all_drives = [r[1:] for r in records if r[0] == target[0][0] and r[2] < upper and r[3] > lower]
    return {
        "worker_pid": target[0][0],
        "measured_target": peak([r[1:] for r in target]),
        "measured_all_work_on_process": peak(all_drives),
        "actual_monotonic_intervals": [r[1:] for r in target],
        "all_work_intersecting_run": all_drives,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("readback", type=Path)
    parser.add_argument("--work-log", type=Path)
    args = parser.parse_args()
    proof = json.loads(args.readback.read_bytes())
    units = json.loads((args.readback.parent / "units.json").read_bytes())
    agents = [u for u in units if u["kind"] == "agent"]
    dispatched = asyncio.run(drive_dispatches(proof["run"]))
    require(len(dispatched) == len(agents), "Temporal dispatch coverage differs from public units")
    result = {
        "run": proof["run"],
        "accepted_agent_attempts": len(agents),
        "admitted": peak([(a["address"], a["admitted_at"], a["settled_at"]) for a in agents]),
        "prepared": peak(
            [(a["address"], a["session_started_at"], a["settled_at"]) for a in agents]
        ),
        "temporal_dispatch": peak(dispatched),
        "temporal_utc_intervals": dispatched,
    }
    if args.work_log:
        result.update(measured(proof, args.work_log))
    save(args.readback.parent / "drive-capacity.json", result)
    print({k: v["peak"] for k, v in result.items() if isinstance(v, dict) and "peak" in v})


if __name__ == "__main__":
    main()
