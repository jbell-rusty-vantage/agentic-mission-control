"""Build and promote the two pinned Temporal workers."""

import asyncio
import logging
from collections.abc import Callable, Sequence
from datetime import timedelta
from typing import Any

from temporalio.api.workflowservice.v1 import SetWorkerDeploymentCurrentVersionRequest
from temporalio.client import Client
from temporalio.common import VersioningBehavior, WorkerDeploymentVersion
from temporalio.service import RPCError, RPCStatusCode
from temporalio.worker import Worker, WorkerDeploymentConfig
from temporalio.worker.workflow_sandbox import SandboxedWorkflowRunner, SandboxRestrictions

from mission_control.adapters.temporal.runtime.activities.tick_activity import TickActivity
from mission_control.adapters.temporal.runtime.capacity_reporter import RunningActivities
from mission_control.adapters.temporal.runtime.deployment import current_deployment_build_id
from mission_control.adapters.temporal.runtime.workflows.run_workflow import RunWorkflow
from mission_control.application.engine.tick import Tick
from mission_control.domain.engine.temporal_names import name_task_queue

log = logging.getLogger(__name__)


def workflow_runner() -> SandboxedWorkflowRunner:
    """Use the process-wide type-check import hooks when replaying workflow code."""
    return SandboxedWorkflowRunner(
        restrictions=SandboxRestrictions.default.with_passthrough_modules("beartype")
    )


def _deployment(installation: str, release: str) -> WorkerDeploymentConfig:
    return WorkerDeploymentConfig(
        version=WorkerDeploymentVersion(deployment_name="mc-" + installation, build_id=release),
        use_worker_versioning=True,
        default_versioning_behavior=VersioningBehavior.PINNED,
    )


def build_scheduler_worker(client: Client, installation: str, release: str, tick: Tick) -> Worker:
    return Worker(
        client,
        task_queue=name_task_queue(installation, "scheduler"),
        workflows=[RunWorkflow],
        workflow_runner=workflow_runner(),
        activities=[TickActivity(tick).run],
        deployment_config=_deployment(installation, release),
        graceful_shutdown_timeout=timedelta(seconds=30),
    )


def build_work_worker(
    client: Client,
    installation: str,
    release: str,
    unit_workflows: Sequence[type],
    unit_activities: Sequence[Callable[..., Any]],
    agent_slots: int,
    running: RunningActivities,
    queue_class: str = "agent",
) -> Worker:
    return Worker(
        client,
        task_queue=name_task_queue(installation, queue_class),
        workflows=unit_workflows,
        workflow_runner=workflow_runner(),
        activities=unit_activities,
        deployment_config=_deployment(installation, release),
        interceptors=[running],
        max_concurrent_activities=4 * agent_slots,
        graceful_shutdown_timeout=timedelta(seconds=30),
    )


def build_compute_worker(
    client: Client, installation: str, release: str, activities: Sequence[Callable[..., Any]]
) -> Worker:
    from mission_control.adapters.temporal.runtime.workflows.call_unit import CallUnitWorkflow
    from mission_control.adapters.temporal.runtime.workflows.callback_wait import (
        CallbackWaitWorkflow,
        LegacyCallbackWaitWorkflow,
    )
    from mission_control.adapters.temporal.runtime.workflows.compute_unit import ComputeUnitWorkflow

    return Worker(
        client,
        task_queue=name_task_queue(installation, "compute"),
        workflows=[
            ComputeUnitWorkflow,
            CallUnitWorkflow,
            CallbackWaitWorkflow,
            LegacyCallbackWaitWorkflow,
        ],
        activities=activities,
        workflow_runner=workflow_runner(),
        deployment_config=_deployment(installation, release),
        max_concurrent_activities=32,
        graceful_shutdown_timeout=timedelta(seconds=30),
    )


async def promote_build(client: Client, installation: str, release: str) -> None:
    deployment = "mc-" + installation
    backoff = iter((1, 2, 4))
    while True:
        try:
            if await current_deployment_build_id(client, client.namespace, deployment) == release:
                return
            await client.workflow_service.set_worker_deployment_current_version(
                SetWorkerDeploymentCurrentVersionRequest(
                    namespace=client.namespace,
                    deployment_name=deployment,
                    build_id=release,
                    identity=client.identity,
                )
            )
            return
        except RPCError as error:
            if error.status == RPCStatusCode.RESOURCE_EXHAUSTED:
                delay = next(backoff, None)
                if delay is None:
                    raise
                # A set may already have committed. Check the current build again first.
                log.info("Deployment %s throttled, rechecking in %ss", deployment, delay)
                await asyncio.sleep(delay)
                continue
            if error.status not in (
                RPCStatusCode.NOT_FOUND,
                RPCStatusCode.FAILED_PRECONDITION,
                RPCStatusCode.INVALID_ARGUMENT,
            ):
                raise
            log.info("Waiting for a poller of %s at %s (%s)", deployment, release, error.status)
            await asyncio.sleep(1)


async def serve_worker(worker: Worker, client: Client, installation: str, release: str) -> None:
    async with worker:
        await promote_build(client, installation, release)
        await asyncio.Event().wait()
