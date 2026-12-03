"""Check the run and unit histories against the Temporal contract of 05 AC-1."""

import asyncio
from pathlib import Path

import yaml
from temporalio.api.enums.v1 import ParentClosePolicy, WorkflowIdReusePolicy
from temporalio.client import Client
from temporalio.common import SearchAttributeKey, VersioningBehavior

from mission_control.adapters.temporal.runtime.deployment import current_deployment_build_id
from mission_control.release import RELEASE


async def assert_histories(env: dict, run: str) -> None:
    tenant = yaml.safe_load(await asyncio.to_thread(Path(env["MC_INSTALLATION_FILE"]).read_bytes))[
        "tenant"
    ]
    installation = env["MC_INSTALLATION"]
    client = await Client.connect(
        env["MC_TEMPORAL_ADDRESS"], namespace=env["MC_TEMPORAL_NAMESPACE"]
    )
    root = f"mc/{installation}/{tenant['application']}/run/{run}"
    assert (
        await current_deployment_build_id(client, client.namespace, "mc-" + installation) == RELEASE
    )
    for address in ("", "scan", "summarize"):
        kind = "agent" if address else "run"
        identity = f"{root}/{address}/attempt:1" if address else root
        handle = client.get_workflow_handle(identity)
        result = await asyncio.wait_for(handle.result(), timeout=30)
        if not address:
            assert result == {"run_id": run, "result": "completed"}
        description = await handle.describe()
        assert description.workflow_type == ("mc.unit.agent.v2" if address else "mc.run.v2")
        expected_queue = "agent" if address else "scheduler"
        assert description.task_queue == f"mc.{installation}.{expected_queue}"
        version = description.raw_info.versioning_info
        assert version.behavior == VersioningBehavior.PINNED
        assert (
            version.deployment_version.deployment_name,
            version.deployment_version.build_id,
        ) == ("mc-" + installation, RELEASE)
        assert await description.static_summary() == (
            f"{address} · attempt 1" if address else "run"
        )
        for key, value in {"McRun": run, "McAddress": address, "McKind": kind}.items():
            assert (
                description.typed_search_attributes.get(SearchAttributeKey.for_keyword(key))
                == value
            )
        history = await handle.fetch_history()
        if not address:
            initial = history.events[0].workflow_execution_started_event_attributes
            assert await client.data_converter.decode(initial.input.payloads) == [
                {
                    "run_id": run,
                    "tenant": tenant["id"],
                    "application": tenant["application"],
                    "prefix": "",
                }
            ]
        assert all(
            b"One SDK: x, version 1." not in event.SerializeToString() for event in history.events
        )
        starts = []
        activities = []
        for event in history.events:
            if event.HasField("workflow_execution_signaled_event_attributes"):
                assert event.workflow_execution_signaled_event_attributes.signal_name == "hint"
            if event.HasField("start_child_workflow_execution_initiated_event_attributes"):
                child = event.start_child_workflow_execution_initiated_event_attributes
                starts.append(child.workflow_id)
                assert child.parent_close_policy == ParentClosePolicy.PARENT_CLOSE_POLICY_ABANDON
                assert (
                    child.workflow_id_reuse_policy
                    == WorkflowIdReusePolicy.WORKFLOW_ID_REUSE_POLICY_ALLOW_DUPLICATE_FAILED_ONLY
                )
            if event.HasField("activity_task_scheduled_event_attributes"):
                activity = event.activity_task_scheduled_event_attributes
                activities.append(activity.activity_type.name)
                assert activity.task_queue.name == description.task_queue
                if activity.activity_type.name in (
                    "tick",
                    "unit.settle_attempt",
                    "unit.claim_hint",
                ):
                    assert activity.start_to_close_timeout.seconds == 60
                    assert activity.retry_policy.maximum_interval.seconds == 30
                    assert activity.retry_policy.maximum_attempts == 0
        if address:
            assert "unit.settle_attempt" in activities and "unit.claim_hint" in activities
        else:
            assert activities and set(activities) == {"tick"}
            assert starts == [f"{root}/scan/attempt:1", f"{root}/summarize/attempt:1"]
