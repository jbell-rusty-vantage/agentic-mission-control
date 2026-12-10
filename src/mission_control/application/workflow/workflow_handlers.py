"""Bind workflow operation requests to the compiler, composer and stage fit services."""

from mission_control.application.workflow.draft_compiler import BoundedCheckReply
from mission_control.application.workflow.fit import FitHandler, FitReply, FitRequest
from mission_control.application.workflow.workflow_composer import WorkflowComposer
from mission_control.application.workflow.workflow_errors import workflow_refusal
from mission_control.application.workflow.workflow_surface import SPECS, ComposeReply
from mission_control.application.workflow.world_reader import WorldUnavailable
from mission_control.domain.engine.compiler.authoring_requests import (
    CheckRequest,
    ValidateRequest,
    validate_manifest,
)
from mission_control.domain.engine.compiler.compile_types import ValidateResult
from mission_control.domain.engine.compiler.compiler import Compiler
from mission_control.domain.surface.edge_types import CallContext, Refusal
from mission_control.domain.surface.operation_spec import Domain


class WorkflowHandlers:
    """The workflow domain's operations: one method per operation, each one call.

    A method's name is the operation's spec name (`workflow_compose`); the registry publishes
    today's name (`compose`) until U16.

    Used by: the dispatcher, through materialize (MappedHandler maps WorldUnavailable with
             workflow_errors.workflow_refusal).
    Calls:   validate_manifest, WorkflowComposer, today's fit closure (StageFit from U05).
    """

    def __init__(self, *, compiler: Compiler, composer: WorkflowComposer, fit: FitHandler) -> None:
        self.compiler = compiler
        self.composer = composer
        self.fit = fit

    async def workflow_validate(
        self, call: CallContext, request: ValidateRequest
    ) -> ValidateResult:
        """Check a manifest with no catalog. See validate_manifest."""
        return validate_manifest(self.compiler, request.manifest)

    async def workflow_compose(self, call: CallContext, request: CheckRequest) -> ComposeReply:
        """Compose a manifest without launching it. See WorkflowComposer.compose."""
        return await self.composer.compose(call, request.manifest, request.workflow_id)

    async def workflow_check(self, call: CallContext, request: CheckRequest) -> BoundedCheckReply:
        """Run the catalog step of compose. See WorkflowComposer.check."""
        return await self.composer.check(call, request.manifest, request.workflow_id)

    async def workflow_fit(
        self, call: CallContext, request: FitRequest
    ) -> FitReply | Refusal | tuple[Refusal, ...]:
        """Judge one stage against every provider. See fit.make_fit (StageFit from U05)."""
        return await self.fit(call, request)


DOMAIN = Domain(
    name="workflow",
    title="Workflow: compose, check and publish a definition",
    question="Is this workflow definition correct, and what exactly will it use?",
    specs=SPECS,
    handlers=WorkflowHandlers,
    error_types=(WorldUnavailable,),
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
        "workflow_fit": "mission_control.application.workflow.fit:make_fit",
    },
    merged={},  # `check` is folded into workflow_compose only at U16 (P-3)
    notes=("Workflow publication joins in U05.",),
)
