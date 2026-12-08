"""05 O-05-16. Exercise SDK/Core behavior on private queues of the disposable Temporal server."""

import asyncio
from contextlib import AsyncExitStack
from dataclasses import asdict, dataclass
from datetime import timedelta
from uuid import uuid4

import pytest
from temporalio import activity, workflow
from temporalio.api.workflowservice.v1 import SetWorkerDeploymentCurrentVersionRequest
from temporalio.client import Client, WorkflowExecutionStatus
from temporalio.common import RetryPolicy, VersioningBehavior
from temporalio.exceptions import FailureError
from temporalio.service import RPCError, RPCStatusCode
from temporalio.worker import Replayer
from tests.acceptance.test_01_architecture import read_env

from mission_control.adapters.temporal.runtime.capacity_reporter import RunningActivities
from mission_control.adapters.temporal.runtime.worker_composition import (
    build_work_worker,
    promote_build,
)
from mission_control.domain.engine.temporal_names import name_task_queue


@workflow.defn(sandboxed=False, versioning_behavior=VersioningBehavior.PINNED)
class ProbeChild:
    def __init__(self):
        self.released = False

    @workflow.signal
    def release(self):
        self.released = True

    @workflow.run
    async def run(self, wait: bool) -> str:
        if wait:
            await workflow.wait_condition(lambda: self.released)
        return workflow.info().workflow_id


@workflow.defn(sandboxed=False, versioning_behavior=VersioningBehavior.PINNED)
class ProbeParent:
    def __init__(self):
        self.advance = False

    @workflow.signal
    def proceed(self):
        self.advance = True

    @workflow.query
    def build(self):
        return workflow.info().get_current_deployment_version().build_id

    @workflow.run
    async def run(self, case: str):
        options = {"start_to_close_timeout": timedelta(minutes=1)}
        if case == "decode":
            return await workflow.execute_activity(
                "typed_input",
                "wrong-shape",
                retry_policy=RetryPolicy(
                    initial_interval=timedelta(seconds=1), maximum_interval=timedelta(seconds=1)
                ),
                **options,
            )
        if case in ("pin", "current"):
            before = await workflow.execute_activity("report_build", **options)
            if case == "pin":
                await workflow.wait_condition(lambda: self.advance)
            after = await workflow.execute_activity("report_build", **options)
            return [before, self.build(), after]
        own = workflow.info().workflow_id
        if case == "gather":
            children = await asyncio.gather(
                *(
                    workflow.start_child_workflow(ProbeChild.run, False, id=own + f"/{n}")
                    for n in range(3)
                )
            )
            values = list(await asyncio.gather(*children))
            cancels = {}
            for kind, identity in (("closed", values[0]), ("missing", own + "/absent")):
                try:
                    await workflow.get_external_workflow_handle(identity).cancel()
                except FailureError as error:
                    cancels[kind] = type(error).__name__
                else:
                    cancels[kind] = "returned"
            return [values, cancels]
        if case == "continue":
            await workflow.start_child_workflow(
                ProbeChild.run,
                True,
                id=own + "/child",
                parent_close_policy=workflow.ParentClosePolicy.ABANDON,
            )
            pending = workflow.start_activity(
                "pending", heartbeat_timeout=timedelta(seconds=2), **options
            )
            await workflow.wait_condition(lambda: self.advance)
            assert not pending.done()
            workflow.continue_as_new("continued")
        await workflow.wait_condition(lambda: self.advance)
        return workflow.info().run_id


@dataclass
class NeedsObject:
    required: int


class Probes:
    def __init__(self, build):
        self.build = build
        self.entered = asyncio.Event()
        self.closed = asyncio.Event()
        self.detail = None

    @activity.defn
    async def report_build(self) -> str:
        return self.build

    @activity.defn
    async def typed_input(self, data: NeedsObject):
        raise AssertionError(f"Malformed data reached activity implementation: {data}")

    @activity.defn
    async def pending(self):
        self.entered.set()
        try:
            while True:
                activity.heartbeat()
                await asyncio.sleep(0.1)
        except asyncio.CancelledError:
            details = activity.cancellation_details()
            self.detail = asdict(details) if details else None
            self.closed.set()
            raise


async def verify_engine_sdk():
    env = read_env()
    client = await Client.connect(
        env["MC_TEMPORAL_ADDRESS"], namespace=env["MC_TEMPORAL_NAMESPACE"]
    )
    fixture = "sdk-" + uuid4().hex[:16]
    queue = name_task_queue(fixture, "agent")
    workers = [ProbeParent, ProbeChild]

    async def start(case):
        return await client.start_workflow(
            ProbeParent.run, case, id=f"{fixture}/{case}", task_queue=queue
        )

    async def build(stack, release):
        probes = Probes(release)
        worker = build_work_worker(
            client,
            fixture,
            release,
            workers,
            [probes.typed_input, probes.report_build, probes.pending],
            1,
            RunningActivities(1),
        )
        await stack.enter_async_context(worker)
        await promote_build(client, fixture, release)
        return probes

    report = {"deployment": "mc-" + fixture}
    request = SetWorkerDeploymentCurrentVersionRequest(
        namespace=client.namespace,
        deployment_name="mc-" + fixture,
        build_id="first",
        identity=client.identity,
    )
    with pytest.raises(RPCError) as denied:
        await client.workflow_service.set_worker_deployment_current_version(request)
    assert denied.value.status in (RPCStatusCode.NOT_FOUND, RPCStatusCode.FAILED_PRECONDITION)
    report["promotion_before_polling"] = denied.value.status.name
    async with asyncio.timeout(150), AsyncExitStack() as stack:
        await build(stack, "first")
        pinned = await start("pin")
        assert await pinned.query(ProbeParent.build) == "first"
        second = await build(stack, "second")
        current = await start("current")
        assert await current.result() == ["second"] * 3
        await pinned.signal(ProbeParent.proceed)
        assert await pinned.result() == ["first"] * 3
        report["pin"] = {"running": "first", "new": "second"}
        gather = await start("gather")
        ids, report["external_cancel"] = await gather.result()
        assert ids == [gather.id + f"/{n}" for n in range(3)]
        await Replayer(workflows=workers).replay_workflow(await gather.fetch_history())
        report["gather_replay"] = ids
        decode = await start("decode")
        try:
            while True:
                description = (await decode.describe()).raw_description
                if (
                    description.pending_activities
                    and description.pending_activities[0].attempt >= 2
                ):
                    attempt = description.pending_activities[0]
                    report["decode"] = {
                        "attempt": attempt.attempt,
                        "message": attempt.last_failure.message,
                        "type": attempt.last_failure.application_failure_info.type,
                    }
                    assert attempt.last_failure.message == "Failed decoding arguments", report[
                        "decode"
                    ]
                    break
                await asyncio.sleep(0.1)
        finally:
            await decode.terminate(reason="Undecodable argument probe finished")
        original = await start("continue")
        await second.entered.wait()
        old = (await original.describe()).run_id
        await original.signal(ProbeParent.proceed)
        current = client.get_workflow_handle(original.id)
        while (await current.describe()).run_id == old:  # noqa: ASYNC110 -- poll the server run id
            await asyncio.sleep(0.1)
        await current.signal(ProbeParent.proceed)
        new = await current.result()
        assert (
            new != old
            and (await client.get_workflow_handle(original.id, run_id=old).describe()).status
            == WorkflowExecutionStatus.CONTINUED_AS_NEW
        )
        child = client.get_workflow_handle(original.id + "/child")
        assert (await child.describe()).status == WorkflowExecutionStatus.RUNNING
        await child.signal(ProbeChild.release)
        assert await child.result() == child.id
        await second.closed.wait()
        assert second.detail and second.detail["not_found"]
        report["continue_as_new"] = {
            "original": old,
            "current": new,
            "abandon_child_completed": True,
            "pending_activity": second.detail,
        }
    print("Engine SDK observation", report, flush=True)
    return report
