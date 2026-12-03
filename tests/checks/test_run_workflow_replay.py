"""Defect: changing the deployed run workflow breaks replay of completed and recovered runs."""

import asyncio
import json
from pathlib import Path

import pytest
from temporalio.client import WorkflowHistory
from temporalio.worker import Replayer

from mission_control.adapters.temporal.runtime.workflows.run_workflow import RunWorkflow
from mission_control.adapters.temporal.workflow_sandbox import coordinator_workflow_runner


@pytest.mark.parametrize("case", ["ac1", "ac2", "ac3", "ac5", "ac7"])
async def test_finished_run_history_replays(case):
    path = Path(__file__).parent / "histories/run" / f"{case}.json"
    recorded = json.loads(await asyncio.to_thread(path.read_bytes))
    history = WorkflowHistory.from_json(recorded["workflow_id"], recorded["history"])
    start = history.events[0].workflow_execution_started_event_attributes
    assert start.workflow_type.name == "mc.run.v2"
    assert history.events[-1].HasField("workflow_execution_completed_event_attributes")
    await Replayer(
        workflows=[RunWorkflow], workflow_runner=coordinator_workflow_runner()
    ).replay_workflow(history)
