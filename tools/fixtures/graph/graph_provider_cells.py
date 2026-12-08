"""Qualify three transfer cells on a private work queue using an admitted SDK baseline."""

import argparse
import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
from uuid import UUID

import yaml
from tests.acceptance.launch_walk import LaunchWalk
from tests.conformance.deep_agents.record_fixture import real_provider
from tests.conformance.deep_agents.worker_cells import verify_worker_cells

from mission_control.domain.engine.unit_wire import UnitRef


async def run(args):
    observation = json.loads((args.baseline / "observation.json").read_bytes())
    assert observation["dispositions"] == {"scan": "accepted", "summarize": "accepted"}
    caller = json.loads((args.baseline.parents[2] / "activation-sdk-profiles.json").read_bytes())[
        "author"
    ]
    name = "s1-recording-author"
    command = [sys.executable, "tools/dev/stack.py", "agent", name]
    for flag, grants in (
        ("--operation", caller["operations"]),
        ("--catalog-item", caller["families"]),
    ):
        for grant in sorted(set(grants)):
            command.extend([flag, grant])
    await asyncio.to_thread(
        subprocess.run,
        command,
        check=True,
        capture_output=True,
        env={**os.environ, "DEV_LEDGER_DIR": os.environ["USERPROFILE"]},
    )
    walk = LaunchWalk(args.baseline / "submitted.yaml", {"topic": "agent SDK versions"}, name)
    installed = await asyncio.to_thread(Path(walk.env["MC_INSTALLATION_FILE"]).read_bytes)
    tenant = yaml.safe_load(installed)["tenant"]
    unit = UnitRef(UUID(tenant["id"]), tenant["application"], UUID(observation["run"]), "scan", 1)
    async with real_provider(walk.env, unit) as fixture:
        print(
            await verify_worker_cells(walk, fixture, record=args.record, transfer_only=True),
            flush=True,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("--record", action="store_true")
    args = parser.parse_args()
    home = Path(__file__).resolve().parents[3] / "deployments/local/.generated/profile"
    os.environ.update(USERPROFILE=str(home), HOME=str(home))
    asyncio.run(run(args))
