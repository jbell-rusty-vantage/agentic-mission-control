"""The compiler's generated operations (03, 12.2) and code snapshot (01, 7.3)."""

from dataclasses import dataclass
from uuid import uuid5

from mission_control.application.authoring.draft_check import (
    BoundedCheckReply,
    DraftCheck,
    bounded_reply,
)
from mission_control.application.authoring.operation_refusal import (
    operation_refusal as operation_refusal,
)
from mission_control.application.authoring.world_reader import WorldUnavailable
from mission_control.application.edge.edge_codes import EDGE_WIRE
from mission_control.domain.engine.compiler.authoring_requests import (
    CheckRequest,
    ValidateRequest,
    validate_manifest,
)
from mission_control.domain.engine.compiler.compile_types import ValidateResult
from mission_control.domain.engine.compiler.findings import Refusal
from mission_control.domain.engine.compiler.registry.compiler_registries import CompilerRegistries
from mission_control.domain.launch.launch_types import WorkflowId
from mission_control.domain.surface.edge_types import (
    CallContext,
    CodeFacts,
    Handler,
    OperationEntry,
)
from mission_control.domain.surface.operation_registry import code_facts


def compiler_code_facts(registries: CompilerRegistries) -> tuple[CodeFacts, ...]:
    """Only refusals have transport status. The edge keeps its ten specific status codes."""
    return tuple(
        code_facts(
            entry.code,
            entry.owner,
            entry.kind,
            entry.retry_safe,
            entry.meaning,
            entry.what_to_change,
            *EDGE_WIRE.get(entry.code, (None, None)),
        )
        for entry in registries.codes()
        if entry.kind is not None and entry.retry_safe is not None
    )


def derive_workflow_id(call: CallContext) -> WorkflowId:
    return WorkflowId(uuid5(call.tenant, call.request_id))


def validate_entry() -> OperationEntry:
    async def validate(call: CallContext, request: ValidateRequest) -> ValidateResult:
        return validate_manifest(request)

    return OperationEntry(
        "validate",
        "read",
        frozenset({"person", "agent"}),
        False,
        ("mc.mission-compose-launch",),
        "Compiler",
        ValidateRequest,
        ValidateResult,
        "Check a workflow manifest's schema, references and expressions without the catalog. "
        "Returns refusals, open items and what was not checked.",
        "find_and_author",
        frozenset({"api", "mcp", "cli"}),
        "manifest",
        validate,
        validate_manifest,
    )


def check_entry(handler: Handler) -> OperationEntry:
    return OperationEntry(
        "check",
        "act",
        frozenset({"person", "agent"}),
        False,
        ("mc.catalog-selection", "mc.mission-compose-launch"),
        "Draft check",
        CheckRequest,
        BoundedCheckReply,
        "Compile a workflow manifest against the catalog. Returns refusals, "
        "open items, the forecast and, when it passes, the lock.",
        "find_and_author",
        frozenset({"api", "mcp", "cli"}),
        "manifest",
        handler,
    )


@dataclass(frozen=True)
class ComposeReply:
    """`compose`: the one authoring call. `validate` always runs; `check` (the compile against
    the catalog) runs only when `validate` refused nothing, since it would refuse the same. Each
    finding names its manifest line. Nothing is sealed, submitted or started: `launched` is
    always false, and `next` says what to do now."""

    outcome: str  # "refused", "open" or "passed"
    launched: bool
    validate: ValidateResult
    check: BoundedCheckReply | None
    next: tuple[str, ...]


COMPOSE_SUMMARY = (
    "Compose a workflow manifest without launching it: validate it, then compile it against "
    "the catalog. Returns every finding with its manifest line and, when it passes, the lock. "
    "Nothing is sealed or started; launching is submit, a person's approval, then start."
)


def compose_entry(handler: Handler) -> OperationEntry:
    return OperationEntry(
        "compose",
        "act",
        frozenset({"person", "agent"}),
        False,
        ("mc.catalog-selection", "mc.mission-compose-launch"),
        "Draft check",
        CheckRequest,
        ComposeReply,
        COMPOSE_SUMMARY,
        "find_and_author",
        frozenset({"api", "mcp", "cli"}),
        "manifest",
        handler,
    )


def _compose_next(outcome: str, reply: BoundedCheckReply | None) -> tuple[str, ...]:
    if outcome == "refused":
        return (
            "Fix each refusal at its line (where, line, remedy.edit when given), then compose "
            "again.",
        )
    if outcome == "open":
        return ("Answer each open item at its line, then compose again.",)
    assert reply is not None and reply.lock is not None
    return (
        f"To launch: submit with workflow_id {reply.workflow_id}, lock_hash "
        f"{reply.lock['hash']} and the inputs; a person approves the launch plan; then start.",
        "Not launching is fine: this composition is recorded as check_result "
        f"{reply.check_result} and needs nothing more.",
    )


def make_authoring_operations(
    draft_check: DraftCheck,
) -> tuple[OperationEntry, OperationEntry, OperationEntry]:
    async def check(call: CallContext, request: CheckRequest) -> BoundedCheckReply | Refusal:
        workflow_id = (
            WorkflowId(request.workflow_id) if request.workflow_id else derive_workflow_id(call)
        )
        try:
            reply = await draft_check.check(
                request.manifest, workflow_id, call.catalog_principal, call
            )
        except WorldUnavailable as error:
            return operation_refusal(
                draft_check.compiler.registries, "WORLD_UNAVAILABLE", error.reason
            )
        return bounded_reply(reply)

    async def compose(call: CallContext, request: CheckRequest) -> ComposeReply | Refusal:
        offline = validate_manifest(ValidateRequest(request.manifest))
        if offline.refusals:
            return ComposeReply("refused", False, offline, None, _compose_next("refused", None))
        checked = await check(call, request)
        if isinstance(checked, Refusal):
            return checked
        outcome = str(checked.outcome)
        return ComposeReply(outcome, False, offline, checked, _compose_next(outcome, checked))

    return validate_entry(), check_entry(check), compose_entry(compose)
