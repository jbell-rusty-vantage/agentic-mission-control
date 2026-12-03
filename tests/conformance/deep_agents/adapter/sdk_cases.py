"""06 Â§18.4 probes at the boundaries of the pinned Temporal SDK on isolated queues."""

from __future__ import annotations

import asyncio
import tomllib
from collections import Counter
from contextlib import AsyncExitStack
from datetime import UTC, datetime
from importlib.metadata import version
from importlib.resources import files
from pathlib import Path
from time import monotonic
from unittest.mock import patch
from uuid import uuid4

from temporalio import activity, workflow
from temporalio.client import Client
from temporalio.exceptions import FailureError
from temporalio.worker import (
    ActivityInboundInterceptor,
    Interceptor,
    WorkflowInboundInterceptor,
    WorkflowOutboundInterceptor,
)
from tests.conformance.deep_agents.adapter.sdk_evidence import SDK_CASES, verify_sdk_reports
from tests.conformance.deep_agents.session_refusals import _admit

from mission_control.adapters.postgres.postgres_run_ledger import PostgresRunLedger
from mission_control.adapters.postgres.postgres_session_recorder import PostgresSessionRecorder
from mission_control.adapters.postgres.scope import AsyncpgLoginPool
from mission_control.adapters.providers.deep_agents import drive
from mission_control.adapters.providers.deep_agents.mapper import StreamMapper
from mission_control.adapters.providers.deep_agents.run_context import CURRENT_RUN
from mission_control.adapters.providers.deep_agents.scripted_model import ScriptedChatModel
from mission_control.adapters.temporal.runtime.activities.drive_session_activity import (
    SessionActivityRegistrations,
)
from mission_control.adapters.temporal.runtime.activities.unit_activities import UnitActivities
from mission_control.adapters.temporal.runtime.worker_composition import (
    build_work_worker,
    promote_build,
)
from mission_control.adapters.temporal.runtime.workflows.agent_unit import AgentUnitWorkflow
from mission_control.application.authoring.provider_source import read_provider_table
from mission_control.application.engine.session_activities import SessionActivities
from mission_control.application.engine.tick import Tick
from mission_control.application.engine.unit_services import UnitServices
from mission_control.domain.engine.expressions import CelExpressionEvaluator
from mission_control.domain.engine.scheduler.scheduler import Scheduler
from mission_control.domain.engine.temporal_names import derive_unit_workflow_id, name_task_queue
from mission_control.domain.engine.unit_wire import Hint


@workflow.defn(sandboxed=False)
class CompletedScope:
    @workflow.run
    async def run(self) -> None:
        return None


class ObserveSDK(Interceptor):
    """Pause at real model/closing boundaries and record what the worker and workflow receive."""

    def reset(self, case):
        self.case = case
        self.reached, self.release = asyncio.Event(), asyncio.Event()
        self.received_cancel = asyncio.Event()
        self.activity_errors, self.signal_errors, self.drives = [], [], []
        self.drive_inputs = []
        self.first_retry_batch = None
        self.points, self.resumes = {}, {}
        self.retry_started = None

    def intercept_activity(self, downstream):
        probe = self

        class ObserveActivity(ActivityInboundInterceptor):
            async def execute_activity(self, inputs):
                name = activity.info().activity_type
                if name == "end_session" and probe.case == "closing":
                    probe.reached.set()
                    await probe.release.wait()
                if name == "drive_session":
                    probe.drives.append((inputs.args[2], activity.info().attempt))
                    probe.drive_inputs.append(inputs.args)
                    if len(probe.drives) == 2:
                        probe.retry_started = monotonic()
                result = await self.next.execute_activity(inputs)
                if (
                    name == "drive_session"
                    and probe.case == "normal_return"
                    and len(probe.drives) == 1
                ):
                    # The package run is complete, but its result has not yet reached the workflow.
                    probe.reached.set()
                    try:
                        while True:
                            activity.heartbeat()
                            await asyncio.sleep(0.1)
                    except asyncio.CancelledError:
                        probe.received_cancel.set()
                        return result
                return result

        return ObserveActivity(downstream)

    def workflow_interceptor_class(self, inputs):
        probe = self

        class ObserveWorkflowCalls(WorkflowOutboundInterceptor):
            async def signal_external_workflow(self, signal):
                try:
                    return await self.next.signal_external_workflow(signal)
                except FailureError as error:
                    if not workflow.unsafe.is_replaying():
                        probe.signal_errors.append(type(error).__name__)
                    raise

            def start_activity(self, inputs):
                handle = self.next.start_activity(inputs)
                if inputs.activity == "drive_session":

                    def observed(task):
                        if not workflow.unsafe.is_replaying():
                            try:
                                task.result()
                            except BaseException as error:
                                cause = getattr(error, "cause", None)
                                probe.activity_errors.append(
                                    (type(error).__name__, type(cause).__name__ if cause else None)
                                )

                    handle.add_done_callback(observed)
                return handle

        class ObserveWorkflow(WorkflowInboundInterceptor):
            def init(self, outbound):
                self.next.init(ObserveWorkflowCalls(outbound))

        return ObserveWorkflow

    async def wait_for_cancel(self):
        self.reached.set()
        async with asyncio.timeout(100):
            while not CURRENT_RUN.get().ctx.cancelled():  # noqa: ASYNC110
                await asyncio.sleep(0.05)
        self.received_cancel.set()

    def observe_model(self):
        original = ScriptedChatModel._astream

        async def measured(model, *args, **kwargs):
            if self.case in ("interrupt", "shutdown") and self.drives == [(1, 1)]:
                await self.wait_for_cancel()
            async for chunk in original(model, *args, **kwargs):
                yield chunk

        return patch.object(ScriptedChatModel, "_astream", measured)

    def observe_points(self):
        original = StreamMapper.part

        async def measured(mapper, part):
            await original(mapper, part)
            if part["type"] == "checkpoints" and mapper.point:
                self.points[CURRENT_RUN.get().ctx.driver] = mapper.point.handle["checkpoint_id"]
                if (
                    self.case == "late_hint"
                    and self.drives == [(1, 1)]
                    and not part["data"].get("next")
                ):
                    await self.wait_for_cancel()

        return patch.object(StreamMapper, "part", measured)

    def observe_resume(self):
        original = drive.classify

        async def measured(graph, config, spec, ctx, **kwargs):
            result = await original(graph, config, spec, ctx, **kwargs)
            if result[1]:
                self.resumes[ctx.driver] = result[1].handle["checkpoint_id"]
            return result

        return patch.object(drive, "classify", measured)

    def observe_batches(self, port):
        append = port.append_entries

        async def measured(*args, **kwargs):
            result = await append(*args, **kwargs)
            if (
                self.case in ("interrupt", "late_hint")
                and self.drives == [(1, 1), (2, 1)]
                and self.first_retry_batch is None
                and activity.info().activity_type == "drive_session"
            ):
                self.first_retry_batch = {"ops": list(args[-1]), "abandoned": result.abandoned}
            return result

        return patch.object(port, "append_entries", measured)


def _outcomes(history):
    names = {}
    completed = Counter()
    for event in history.events:
        if event.HasField("activity_task_scheduled_event_attributes"):
            names[event.event_id] = (
                event.activity_task_scheduled_event_attributes.activity_type.name
            )
        if event.HasField("activity_task_completed_event_attributes"):
            completed[names[event.activity_task_completed_event_attributes.scheduled_event_id]] += 1
    return completed


async def verify_sdk_cases(walk, fixture, *, record=False):
    assert version("temporalio") == "1.34.0"
    env = walk.env
    client = await Client.connect(
        env["MC_TEMPORAL_ADDRESS"], namespace=env["MC_TEMPORAL_NAMESPACE"]
    )
    installation = "sdk-" + uuid4().hex[:16]
    queue = name_task_queue(installation, "agent")
    observer = ObserveSDK()
    units = UnitServices(PostgresRunLedger(fixture.pool), fixture.recorder)
    owns = UnitActivities(units)
    pins = tomllib.loads(
        (files("mission_control.adapters.providers.deep_agents") / "pins.toml").read_text()
    )["pins"]
    sessions = SessionActivities(
        {fixture.adapter.pin.provider: fixture.adapter},
        units,
        read_provider_table(Path(env["MC_PROVIDER_TABLE_DIR"])),
        fixture.recorder,
        fixture.custody,
        pins,
    )
    acts = [
        *SessionActivityRegistrations(sessions).activities(),
        owns.settle_attempt,
        owns.claim_hint,
    ]

    def new_worker():
        return build_work_worker(
            client, installation, "sdk-1", [AgentUnitWorkflow, CompletedScope], acts, 1, observer
        )

    reports = {}
    async with AsyncExitStack() as stack:
        api = AsyncpgLoginPool("mc_api", env["MC_DATABASE_URL_API"])
        decider = AsyncpgLoginPool("mc_decider", env["MC_DATABASE_URL_DECIDER"])
        stack.push_async_callback(api.close)
        stack.push_async_callback(decider.close)
        tick = Tick(
            PostgresRunLedger(decider),
            Scheduler(CelExpressionEvaluator()),
            env["MC_INSTALLATION"],
            lambda: datetime.now(UTC),
        )
        worker = await stack.enter_async_context(new_worker())
        await promote_build(client, installation, "sdk-1")
        stack.enter_context(observer.observe_model())
        stack.enter_context(observer.observe_points())
        stack.enter_context(observer.observe_resume())
        stack.enter_context(observer.observe_batches(fixture.recorder.port))
        for case in SDK_CASES:
            observer.reset(case)
            start = await _admit(walk, fixture, api, tick)
            # Close an existing scope, so a signal to a nonexistent id cannot pass the case.
            await client.execute_workflow(
                CompletedScope.run, id=start.scope_workflow_id, task_queue=queue
            )
            handle = await client.start_workflow(
                AgentUnitWorkflow.run,
                args=[start, None],
                id=derive_unit_workflow_id(start.scope_workflow_id, "scan", 1),
                task_queue=queue,
            )
            try:
                if case != "closed_scope":
                    await asyncio.wait_for(observer.reached.wait(), 60)
                at = monotonic()
                if case == "closing":
                    await handle.cancel()
                    observer.release.set()
                elif case in ("interrupt", "late_hint", "normal_return"):
                    await handle.signal(AgentUnitWorkflow.hint, Hint("interrupt"))
                    await asyncio.wait_for(observer.received_cancel.wait(), 40)
                elif case == "shutdown":
                    await asyncio.wait_for(worker.shutdown(), 90)
                    worker = await stack.enter_async_context(new_worker())
                await asyncio.wait_for(handle.result(), 90)
            finally:
                observer.release.set()
            history = await handle.fetch_history()
            completed = _outcomes(history)
            for activity_name in (
                "end_session",
                "unit.settle_attempt",
                "teardown",
                "unit.claim_hint",
            ):
                assert completed[activity_name] == 1, (case, completed)
            rows = await PostgresSessionRecorder(api).session_entries(
                fixture.scope, start.unit.run_id, "scan/attempt:1/session:1", None, 100
            )
            (end,) = [r for r in rows if r.kind == "session_ended"]
            assert end.facts["settlement"] == "complete" and end.facts["complete"], (case, end)
            assert (await units.read_gate(start.unit)).settled
            if case == "closing":
                view = walk.reply(
                    await asyncio.to_thread(
                        walk.request, "list_units", {"run_id": str(start.unit.run_id)}
                    )
                )
                (scan,) = [unit for unit in view["units"] if unit["address"] == start.unit.address]
                assert (scan["attempt"], scan["settlement"]) == (start.unit.attempt, "complete")
            if case == "closed_scope":
                assert observer.signal_errors == ["ApplicationError"]
                assert any(
                    e.HasField("signal_external_workflow_execution_failed_event_attributes")
                    for e in history.events
                )
            if case == "closing":
                (requested,) = [
                    e.event_id
                    for e in history.events
                    if e.HasField("workflow_execution_cancel_requested_event_attributes")
                ]
                (scheduled,) = [
                    e.event_id
                    for e in history.events
                    if e.HasField("activity_task_scheduled_event_attributes")
                    and e.activity_task_scheduled_event_attributes.activity_type.name
                    == "end_session"
                ]
                assert requested > scheduled
                assert not any(
                    e.HasField("activity_task_canceled_event_attributes") for e in history.events
                )
            if case in ("interrupt", "late_hint"):
                assert observer.drives == [(1, 1), (2, 1)]
                assert observer.first_retry_batch["ops"] == [
                    {"op": "abandon_open", "reason": "interrupted"}
                ]
                if case == "late_hint":
                    assert observer.first_retry_batch["abandoned"] == 0
                assert observer.retry_started - at < 40
                assert observer.activity_errors == [("ActivityError", "CancelledError")]
            if case == "normal_return":
                assert observer.drives == [(1, 1)] and not observer.activity_errors
            if case == "shutdown":
                assert observer.drives == [(1, 1), (1, 2)], observer.drives
                assert observer.drive_inputs[0] == observer.drive_inputs[1]
                assert observer.received_cancel.is_set() and not observer.activity_errors
            if case in ("interrupt", "late_hint", "shutdown"):
                point = observer.resumes[observer.drives[-1]]
                assert point == observer.points[(1, 1)], (observer.resumes, observer.points)
                assert any(
                    r.kind == "point" and r.facts["handle"]["checkpoint_id"] == point for r in rows
                )
                (model,) = [r for r in rows if r.kind == "model_call"]
                assert model.state == "closed" and model.facts["input_tokens"] == 120
            reports[case] = {
                "run": str(start.unit.run_id),
                "workflow": handle.id,
                "drives": observer.drives,
                "resumed_at": list(observer.resumes.values()),
                "workflow_activity_errors": observer.activity_errors,
                "signal_errors": observer.signal_errors,
                "activity_cancel_seen": observer.received_cancel.is_set(),
                "closing_activity": "end_session" if case == "closing" else None,
                **(
                    {"first_retry_batch": observer.first_retry_batch}
                    if observer.first_retry_batch
                    else {}
                ),
                "closing_activity_completions": {
                    name: completed[name]
                    for name in (
                        "end_session",
                        "unit.settle_attempt",
                        "teardown",
                        "unit.claim_hint",
                    )
                },
                "settlement": end.facts["settlement"],
                "resume_delay_seconds": (
                    observer.retry_started - at if case in ("interrupt", "late_hint") else None
                ),
                "resumed_from_last_point": (
                    observer.resumes[observer.drives[-1]] == observer.points[(1, 1)]
                    if case in ("interrupt", "late_hint", "shutdown")
                    else None
                ),
            }
            print("SDK observation", case, reports[case], flush=True)
    verify_sdk_reports(walk, reports, record=record)
    return reports
