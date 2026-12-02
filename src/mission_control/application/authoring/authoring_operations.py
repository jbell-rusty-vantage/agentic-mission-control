"""The compiler's generated operations (03, 12.2) and code snapshot (01, 7.3)."""

from uuid import uuid5

from mission_control.application.authoring.draft_check import (
    BoundedCheckReply,
    DraftCheck,
    bounded_reply,
)
from mission_control.application.authoring.world_reader import WorldUnavailable
from mission_control.application.edge.edge_codes import EDGE_WIRE, fingerprint
from mission_control.domain.engine.canonical_json import Hash
from mission_control.domain.engine.compiler.authoring_requests import (
    CheckRequest,
    ValidateRequest,
    validate_manifest,
)
from mission_control.domain.engine.compiler.compile_types import ValidateResult
from mission_control.domain.engine.compiler.findings import Refusal, Remedy
from mission_control.domain.engine.compiler.manifest_types import JsonPointer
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


def operation_refusal(
    registries: CompilerRegistries,
    code: str,
    reason: str | None = None,
    where: str = "",
    document: Hash | None = None,
    why: str | None = None,
) -> Refusal:
    entry = registries.entry(code)
    if entry.kind is None or entry.retry_safe is None:
        raise ValueError(f"{code} is not a refusal")
    what = entry.meaning
    remedy = entry.what_to_change
    if code == "WORLD_UNAVAILABLE":
        what = {
            "catalog": "The catalog could not be read.",
            "provider_table": "The Provider table could not be read.",
            "lookup": "A registered lookup could not be read.",
            "changing": "The catalog generation or table version changed on every attempt.",
        }[str(reason)]
        why = "Compile needs one catalog generation and one provider table version."
        remedy = "The World reader tried three times. MCP and missionctl repeat the operation."
    return Refusal(
        code,
        reason,
        JsonPointer(where),
        what,
        why or entry.meaning,
        entry.retry_safe,
        Remedy(remedy),
        f"refusal:{code}",
        entry.kind,
        fingerprint(code, reason, where, document),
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


def make_authoring_operations(draft_check: DraftCheck) -> tuple[OperationEntry, OperationEntry]:
    async def check(call: CallContext, request: CheckRequest) -> BoundedCheckReply | Refusal:
        workflow_id = (
            WorkflowId(request.workflow_id) if request.workflow_id else derive_workflow_id(call)
        )
        try:
            reply = await draft_check.check(request.manifest, workflow_id, call.subject, call)
        except WorldUnavailable as error:
            return operation_refusal(
                draft_check.compiler.registries, "WORLD_UNAVAILABLE", error.reason
            )
        return bounded_reply(reply)

    return validate_entry(), check_entry(check)
