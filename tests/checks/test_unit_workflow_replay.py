"""Defect: changing the unit workflow shape under its deployed name breaks running units."""

import asyncio
from pathlib import Path

import pytest
from temporalio.client import WorkflowHistory
from temporalio.worker import Replayer

from mission_control.adapters.temporal.runtime.workflows.agent_unit import AgentUnitWorkflow
from mission_control.adapters.temporal.workflow_sandbox import coordinator_workflow_runner

HISTORIES = Path(__file__).with_name("histories")


@pytest.mark.parametrize("walk", ["ac1", "ac4", "ac5"])
async def test_finished_unit_histories_replay(walk: str) -> None:
    paths = sorted(HISTORIES.glob(f"{walk}-*.json"))
    assert paths, f"no finished unit history has been recorded for {walk}"
    replayer = Replayer(
        workflows=[AgentUnitWorkflow], workflow_runner=coordinator_workflow_runner()
    )
    for path in paths:
        history = WorkflowHistory.from_json(
            path.stem, await asyncio.to_thread(path.read_text, encoding="utf-8")
        )
        assert (
            history.events[0].workflow_execution_started_event_attributes.workflow_type.name
            == "mc.unit.agent.v2"
        )
        assert history.events[-1].HasField("workflow_execution_completed_event_attributes")
        await replayer.replay_workflow(history)
