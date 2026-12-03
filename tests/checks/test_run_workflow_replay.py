"""Defect: changing the deployed run workflow breaks replay of completed and recovered runs."""

import asyncio
import json
from pathlib import Path

import pytest
from temporalio import workflow
from temporalio.client import WorkflowHistory
from temporalio.worker import (
    Interceptor,
    Replayer,
    WorkflowInboundInterceptor,
    WorkflowOutboundInterceptor,
)

from mission_control.adapters.temporal.runtime.workflows.run_workflow import RunWorkflow
from mission_control.adapters.temporal.workflow_sandbox import coordinator_workflow_runner


class ReplayTickIds(Interceptor):
    def __init__(self):
        self.ids = []

    def workflow_interceptor_class(self, options):
        options.unsafe_extern_functions["record_tick_id"] = self.ids.append
        return TickWorkflow


class TickWorkflow(WorkflowInboundInterceptor):
    def init(self, outbound):
        self.next.init(TickActivities(outbound))


class TickActivities(WorkflowOutboundInterceptor):
    def start_activity(self, call):
        if call.activity == "tick":
            workflow.extern_functions()["record_tick_id"](str(call.args[0].tick_id))
        return self.next.start_activity(call)


@pytest.mark.parametrize("case", ["ac1", "ac2", "ac3", "ac5", "ac7"])
async def test_finished_run_history_replays(case):
    path = Path(__file__).parent / "histories/run" / f"{case}.json"
    recorded = json.loads(await asyncio.to_thread(path.read_bytes))
    history = WorkflowHistory.from_json(recorded["workflow_id"], recorded["history"])
    start = history.events[0].workflow_execution_started_event_attributes
    assert start.workflow_type.name == "mc.run.v2"
    assert history.events[-1].HasField("workflow_execution_completed_event_attributes")
    expected = [
        json.loads(scheduled.input.payloads[0].data)["tick_id"]
        for event in history.events
        if event.HasField("activity_task_scheduled_event_attributes")
        and (scheduled := event.activity_task_scheduled_event_attributes).activity_type.name
        == "tick"
    ]
    ticks = ReplayTickIds()
    await Replayer(
        workflows=[RunWorkflow], workflow_runner=coordinator_workflow_runner(), interceptors=[ticks]
    ).replay_workflow(history)
    assert expected and ticks.ids == expected
