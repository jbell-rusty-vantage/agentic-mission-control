"""Replay recorded Temporal call histories on the candidate workflow implementation."""

import argparse
import asyncio
from pathlib import Path
from uuid import UUID

from temporalio.client import Client
from temporalio.worker import Replayer
from tools.fixtures.graph.graph_session import ROOT, save

from mission_control.adapters.temporal.runtime.worker_composition import workflow_runner
from mission_control.adapters.temporal.runtime.workflows.call_unit import CallUnitWorkflow
from mission_control_db_contract.disposable import read_env_file


async def replay(args):
    env = read_env_file(ROOT / "deployments/local/.generated/local.env")
    client = await Client.connect(
        env["MC_TEMPORAL_ADDRESS"], namespace=env["MC_TEMPORAL_NAMESPACE"]
    )
    runner = Replayer(workflows=[CallUnitWorkflow], workflow_runner=workflow_runner())
    receipts = []
    for run in args.run_id:
        flows = [
            flow
            async for flow in client.list_workflows(query=f"McRun = '{run}' AND McKind = 'call'")
        ]
        if len(flows) != 1:
            raise ValueError(f"Expected one covered-call workflow for {run}, found {len(flows)}")
        history = await client.get_workflow_handle(
            flows[0].id, run_id=flows[0].run_id
        ).fetch_history()
        await runner.replay_workflow(history)
        receipts.append(
            {
                "parent": str(run),
                "workflow": flows[0].id,
                "history": flows[0].run_id,
                "events": len(history.events),
                "closed": flows[0].close_time is not None,
                "replayed": True,
            }
        )
    save(args.out, receipts)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", action="append", type=UUID, required=True)
    parser.add_argument("--out", type=Path, required=True)
    asyncio.run(replay(parser.parse_args()))
