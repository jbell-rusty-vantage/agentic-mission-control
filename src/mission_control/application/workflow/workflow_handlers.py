"""Bind workflow operation requests to the compiler, composer and stage fit services."""

from mission_control.application.catalog.catalog_errors import CATALOG_ERROR_TYPES
from mission_control.application.workflow.fit import StageFit
from mission_control.application.workflow.publication import WorkflowPublisher
from mission_control.application.workflow.workflow_composer import WorkflowComposer
from mission_control.application.workflow.workflow_errors import workflow_refusal
from mission_control.application.workflow.workflow_surface import (
    SPECS,
    CheckReply,
    ComposeReply,
    FitReply,
    FitRequest,
)
from mission_control.application.workflow.world_reader import WorldUnavailable
from mission_control.domain.engine.compiler.authoring_requests import (
    CheckRequest,
    ValidateRequest,
    validate_manifest,
)
from mission_control.domain.engine.compiler.compile_types import ValidateResult
from mission_control.domain.engine.compiler.compiler import Compiler
from mission_control.domain.launch.launch_types import PublishedWorkflow, PublishWorkflowRequest
from mission_control.domain.surface.edge_types import CallContext, Refused
from mission_control.domain.surface.operation_spec import Domain


class WorkflowHandlers:
    """The workflow domain's operations: one method per operation, each one call.

    A method's name is the operation's spec name (`workflow_compose`); the registry publishes
    today's name (`compose`) until U16.

    Used by: the dispatcher, through materialize (MappedHandler maps WorldUnavailable with
             workflow_errors.workflow_refusal).
    Calls:   validate_manifest, WorkflowComposer, StageFit.
    """

    def __init__(
        self,
        *,
        compiler: Compiler,
        composer: WorkflowComposer,
        publisher: WorkflowPublisher,
        stage_fit: StageFit,
    ) -> None:
        self.compiler = compiler
        self.composer = composer
        self.publisher = publisher
        self.stage_fit = stage_fit

    async def workflow_validate(
        self, call: CallContext, request: ValidateRequest
    ) -> ValidateResult:
        """Check a manifest with no catalog. See validate_manifest."""
        return validate_manifest(self.compiler, request.manifest)

    async def workflow_compose(self, call: CallContext, request: CheckRequest) -> ComposeReply:
        """Compose a manifest without launching it. See WorkflowComposer.compose."""
        return await self.composer.compose(call, request.manifest, request.workflow_id)

    async def workflow_check(self, call: CallContext, request: CheckRequest) -> CheckReply:
        """Run the catalog step of compose. See WorkflowComposer.check."""
        return await self.composer.check(call, request.manifest, request.workflow_id)

    async def workflow_fit(self, call: CallContext, request: FitRequest) -> FitReply:
        """Judge one stage against every provider. See StageFit.fit."""
        return await self.stage_fit.fit(call, request.manifest, request.stage, request.stamp)

    async def workflow_publish(
        self, call: CallContext, request: PublishWorkflowRequest
    ) -> PublishedWorkflow:
        """Publish an approved workflow. See WorkflowPublisher.publish."""
        return await self.publisher.publish(call, request)


DOMAIN = Domain(
    name="workflow",
    title="Workflow: compose, check and publish a definition",
    question="Is this workflow definition correct, and what exactly will it use?",
    specs=SPECS,
    handlers=WorkflowHandlers,
    error_types=(WorldUnavailable, Refused, *CATALOG_ERROR_TYPES),
    to_refusal=workflow_refusal,  # from workflow_errors.py
    services={
        "workflow_validate": (
            "mission_control.domain.engine.compiler.authoring_requests:validate_manifest"
        ),
        "workflow_compose": (
            "mission_control.application.workflow.workflow_composer:WorkflowComposer.compose"
        ),
        "workflow_check": (
            "mission_control.application.workflow.workflow_composer:WorkflowComposer.check"
        ),
        "workflow_publish": (
            "mission_control.application.workflow.publication:WorkflowPublisher.publish"
        ),
        "workflow_fit": "mission_control.application.workflow.fit:StageFit.fit",
    },
    merged={},  # `check` is folded into workflow_compose only at U16 (P-3)
)
