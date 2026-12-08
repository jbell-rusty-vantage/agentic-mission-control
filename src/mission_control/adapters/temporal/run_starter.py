"""Temporal implementation of the run starter (05, 7.10)."""

from collections.abc import Awaitable, Callable, Mapping
from typing import Literal
from uuid import UUID

from temporalio.client import Client
from temporalio.common import (
    SearchAttributeKey,
    SearchAttributePair,
    TypedSearchAttributes,
    WorkflowIDConflictPolicy,
    WorkflowIDReusePolicy,
)
from temporalio.exceptions import WorkflowAlreadyStartedError
from temporalio.service import RPCError, RPCStatusCode

from mission_control.application.ports.faults import ServiceUnavailable
from mission_control.domain.engine.temporal_names import (
    RUN_WORKFLOW,
    build_labels,
    derive_run_workflow_id,
    derive_scope_workflow_id,
    name_task_queue,
)
from mission_control.domain.engine.unit_wire import Hint, RunInput


def build_search_attributes(labels: Mapping[str, str]) -> TypedSearchAttributes:
    return TypedSearchAttributes(
        [
            SearchAttributePair(SearchAttributeKey.for_keyword(key), value)
            for key, value in labels.items()
        ]
    )


class TemporalRunStarter:
    def __init__(self, connect: Callable[[], Awaitable[Client]], installation: str) -> None:
        self.connect = connect
        self.installation = installation

    async def wake_command(self, application: str, run: UUID, scope: str) -> None:
        workflow = derive_scope_workflow_id(
            derive_run_workflow_id(self.installation, application, run), scope
        )
        try:
            client = await self.connect()
            await client.get_workflow_handle(workflow).signal("hint", Hint("command_accepted"))
        except RPCError as exc:
            # A concurrent tick can already have closed the workflow after the commit.
            if exc.status == RPCStatusCode.NOT_FOUND:
                return
            if exc.status in (RPCStatusCode.UNAVAILABLE, RPCStatusCode.DEADLINE_EXCEEDED):
                raise ServiceUnavailable("temporal") from exc
            raise
        except (ConnectionError, TimeoutError) as exc:
            raise ServiceUnavailable("temporal") from exc

    async def start(self, run: RunInput) -> Literal["started", "already_started"]:
        try:
            client = await self.connect()
            await client.start_workflow(
                RUN_WORKFLOW,
                run,
                id=derive_run_workflow_id(self.installation, run.application, run.run_id),
                task_queue=name_task_queue(self.installation, "scheduler"),
                id_reuse_policy=WorkflowIDReusePolicy.ALLOW_DUPLICATE_FAILED_ONLY,
                id_conflict_policy=WorkflowIDConflictPolicy.FAIL,
                search_attributes=build_search_attributes(build_labels(run.run_id, "", "run")),
                static_summary="run",
            )
        except WorkflowAlreadyStartedError:
            return "already_started"
        except RPCError as exc:
            if exc.status in (RPCStatusCode.UNAVAILABLE, RPCStatusCode.DEADLINE_EXCEEDED):
                raise ServiceUnavailable("temporal") from exc
            raise
        except (ConnectionError, TimeoutError) as exc:
            raise ServiceUnavailable("temporal") from exc
        return "started"
