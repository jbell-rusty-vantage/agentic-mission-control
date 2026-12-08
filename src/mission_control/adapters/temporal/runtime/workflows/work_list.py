"""Issue the starts and cancels a committed tick returned."""

import asyncio
from contextlib import suppress
from itertools import batched

from temporalio import workflow
from temporalio.common import WorkflowIDReusePolicy
from temporalio.exceptions import FailureError, WorkflowAlreadyStartedError
from temporalio.workflow import ParentClosePolicy

with workflow.unsafe.imports_passed_through():
    from mission_control.adapters.temporal.run_starter import build_search_attributes
    from mission_control.domain.engine.engine_errors import NotBuilt
    from mission_control.domain.engine.temporal_names import (
        LEGACY_CALLBACK_WAIT,
        QUEUE_OF_KIND,
        RUN_WORKFLOW,
        UNIT_WORKFLOW,
        build_labels,
        build_summary,
        derive_scope_workflow_id,
        derive_unit_workflow_id,
        name_sibling_queue,
    )
    from mission_control.domain.engine.unit_wire import UnitStart, WorkList


async def _start(start: UnitStart, own_id: str, own_queue: str) -> None:
    unit = start.unit
    child_id = derive_unit_workflow_id(own_id, unit.address, unit.attempt)
    kind = UNIT_WORKFLOW[start.kind]
    if start.kind == "wait" and not workflow.patched("stable-callback-wait-type"):
        kind = LEGACY_CALLBACK_WAIT
    try:
        await workflow.start_child_workflow(
            kind,
            args=[start, None],
            id=child_id,
            task_queue=name_sibling_queue(own_queue, QUEUE_OF_KIND[start.kind]),
            parent_close_policy=ParentClosePolicy.ABANDON,
            id_reuse_policy=WorkflowIDReusePolicy.ALLOW_DUPLICATE_FAILED_ONLY,
            static_summary=build_summary(unit.address, unit.attempt),
            search_attributes=build_search_attributes(
                build_labels(unit.run_id, unit.address, start.kind)
            ),
        )
    except WorkflowAlreadyStartedError:
        pass
    except (FailureError, RuntimeError) as error:
        if isinstance(error, RuntimeError) and "Unknown child start fail cause" not in str(error):
            raise
        workflow.logger.warning("Could not start unit %s (%s)", child_id, type(error).__name__)


async def execute_work(work: WorkList, own_id: str, own_queue: str) -> None:
    for child in getattr(work, "scopes", ()):
        identity = derive_scope_workflow_id(own_id.split("/scope/", 1)[0], child.prefix)
        with suppress(WorkflowAlreadyStartedError):
            await workflow.start_child_workflow(
                RUN_WORKFLOW,
                child,
                id=identity,
                task_queue=own_queue,
                parent_close_policy=ParentClosePolicy.ABANDON,
                id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE,
            )
    for batch in batched(work.start, 100):
        await asyncio.gather(*(_start(start, own_id, own_queue) for start in batch))
    for unit in work.cancel:
        identity = derive_unit_workflow_id(own_id, unit.address, unit.attempt)
        with suppress(FailureError):
            await workflow.get_external_workflow_handle(identity).cancel()
    if work.operators or work.resolve:
        raise NotBuilt("operator or resolve work")
