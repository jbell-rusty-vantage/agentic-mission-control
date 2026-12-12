"""Declare the workflow operations for checking, composing and publishing manifests.

A successful reply carries findings about the manifest. Check remains published
until compose absorbs it in U16. Publication records an approved workflow in the catalog.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from mission_control.application.ports.check_results_port import Outcome
from mission_control.domain.catalog.catalog_items import EXACT_REF_PATTERN
from mission_control.domain.engine.canonical_json import Hash
from mission_control.domain.engine.compiler.authoring_requests import (
    CheckRequest,
    ValidateRequest,
    validate_offline,
)
from mission_control.domain.engine.compiler.compile_types import ValidateResult, WorldRead
from mission_control.domain.engine.compiler.findings import OpenItem, Refusal
from mission_control.domain.engine.compiler.findings import Warning as CompileWarning
from mission_control.domain.engine.compiler.manifest_types import Ref
from mission_control.domain.launch.launch_types import (
    PublishedWorkflow,
    PublishWorkflowRequest,
    WorkflowId,
)
from mission_control.domain.surface.constraints import ADDRESS_CHARS, SHA256_HASH, Length, Pattern
from mission_control.domain.surface.edge_types import JsonValue, PrincipalKind, Surface
from mission_control.domain.surface.operation_spec import (
    Example,
    OperationSpec,
    Rendered,
    Repeat,
    TodayFacts,
)

Document = Mapping[str, JsonValue]


@dataclass(frozen=True)
class FitRequest:
    """Name a draft stage and optionally require a particular catalog stamp."""

    manifest: bytes
    stage: str
    stamp: str | None = None


@dataclass(frozen=True)
class FitLine:
    """Report one provider's ability to run the stage and the compiler's findings."""

    provider: Ref
    outcome: Literal["fits", "refused", "not_runnable"]
    refusals: tuple[Refusal, ...]
    warnings: tuple[CompileWarning, ...]


@dataclass(frozen=True)
class FitReply:
    """Report the judgments or partial stage findings and account for omissions."""

    lines: tuple[FitLine, ...]
    trimmed: int
    table_version: str
    refusals: tuple[Refusal, ...] = ()
    open_items: tuple[OpenItem, ...] = ()
    omitted_refusals: int = 0
    omitted_open_items: int = 0
    omitted_lines: int = 0
    stamp: str | None = None


@dataclass(frozen=True)
class CheckReply:
    """The bounded reply to a draft check, including counts of omitted findings."""

    check_result: UUID
    outcome: Outcome
    workflow_id: WorkflowId
    manifest_hash: Hash
    read_at: WorldRead
    counts: Mapping[str, int]
    refusals: tuple[Document, ...]
    open_items: tuple[Document, ...]
    warnings: tuple[Document, ...]
    forecast: Document | None
    forecast_hash: Hash | None
    lock: Document | None
    omitted: Mapping[str, int]
    characters: int


FEATURES = ("mc.mission-compose-launch",)
EVERYWHERE: frozenset[Surface] = frozenset({"api", "cli", "mcp"})
PEOPLE_AND_AGENTS: frozenset[PrincipalKind] = frozenset({"person", "agent"})
SEED = "deployments/workflow-seed/workflows"
SEED_WORKFLOWS = (
    "delegate-call",
    "findings-swarm",
    "question-map",
    "report-optimizer",
    "research-review",
    "research-two-vendors",
    "triage-route",
)
MANIFEST_NOTE = "The workflow manifest (YAML): a file path on the CLI, the text itself over MCP."
MANIFEST = ("manifest", "manifest")
# The catalog's grammar for an exact ref, with the kind fixed to `workflow`.
EXACT_WORKFLOW_REF = Pattern(
    "workflow:" + EXACT_REF_PATTERN.removeprefix("^").removesuffix("$").split(":", 1)[1],
    "an exact workflow ref `workflow:name@version` (not `@latest`)",
)
DESCRIPTION_CHARS = 2000  # The catalog's existing bound on descriptions.
MAX_EXAMPLES = 20  # The most worked inputs a workflow can publish.


@dataclass(frozen=True)
class ComposeReply:
    """`compose`: the one authoring call. `validate` always runs; `check` (the compile against
    the catalog) runs only when `validate` refused nothing, since it would refuse the same. Each
    finding names its manifest line. Nothing is sealed, submitted or started: `launched` is
    always false, and `next` says what to do now."""

    outcome: str  # "refused", "open" or "passed"
    launched: bool
    validate: ValidateResult
    check: CheckReply | None
    next: tuple[str, ...]


def _line_of_pointer(reply: ValidateResult, pointer: str) -> str:
    return next(
        (f"line {location.line}" for location in reply.locations if location.pointer == pointer),
        pointer or "(document)",
    )


def render_validate(reply: ValidateResult) -> Rendered:
    """Show offline findings with their source locations and remedies."""
    lines: list[str] = []
    findings: tuple[Refusal | OpenItem, ...] = (*reply.refusals, *reply.open_items)
    for finding in findings:
        lines.extend(
            (
                f"{finding.code} at {_line_of_pointer(reply, finding.where)}: {finding.what}",
                finding.remedy.text,
            )
        )
    lines.append(f"Checks requiring the catalog: {len(reply.not_checked)}")
    if reply.refusals:
        headline = f"Invalid workflow: {len(reply.refusals)} refusal(s)"
        next_calls = ("Fix the listed refusals and run workflow_validate again",)
    elif reply.open_items:
        headline = f"Workflow has {len(reply.open_items)} open item(s)"
        next_calls = ("Answer the open items and run workflow_validate again",)
    else:
        headline = "Workflow passed offline validation"
        next_calls = ("workflow_compose <same manifest>",)
    return Rendered(headline=headline, lines=tuple(lines), next=next_calls)


def render_check(reply: CheckReply) -> Rendered:
    """Show the recorded check, its findings and any lock available for launch."""
    lines = [f"Check result {reply.check_result} for workflow {reply.workflow_id}"]
    for finding in (*reply.refusals, *reply.open_items, *reply.warnings):
        lines.append(
            f"{finding.get('code')} at line {finding.get('line', '?')}: {finding.get('what')}"
        )
    lines.extend(f"{count} {kind} omitted" for kind, count in reply.omitted.items() if count)
    next_calls = ("Address the findings and compose again",)
    if reply.lock is not None:
        lock_hash = reply.lock.get("hash")
        lines.append(f"Lock {lock_hash}")
        next_calls = (
            f"launch_submit workflow_id={reply.workflow_id} "
            f"lock_hash={lock_hash} inputs=<json> <same manifest>",
        )
    return Rendered(headline=f"Check: {reply.outcome}", lines=tuple(lines), next=next_calls)


def render_compose(reply: ComposeReply) -> Rendered:
    """Show the furthest completed check and what the author can do next."""
    result = render_validate(reply.validate) if reply.check is None else render_check(reply.check)
    return Rendered(
        headline=f"Compose: {reply.outcome}",
        lines=(*result.lines, "Nothing was launched."),
        next=result.next,
    )


def render_fit(reply: FitReply) -> Rendered:
    """Show which providers fit this stage and any omitted findings."""
    lines: tuple[str, ...] = ()
    for line in reply.lines:
        lines += (f"{line.outcome:<13} {line.provider}",)
        lines += tuple(f"    {finding.code}: {finding.what}" for finding in line.refusals[:3])
    lines += tuple(
        f"{finding.code} at {finding.where}: {finding.what}" for finding in reply.refusals
    )
    lines += tuple(
        f"open {finding.code} at {finding.where}: {finding.what}" for finding in reply.open_items
    )
    cut = reply.trimmed + reply.omitted_lines + reply.omitted_refusals + reply.omitted_open_items
    if cut:
        lines += (
            f"({cut} line(s) shortened or left out to keep the reply within 2,000 characters)",
        )
    fits = sum(1 for line in reply.lines if line.outcome == "fits")
    head = (
        f"The stage is not whole yet: {len(reply.refusals) + reply.omitted_refusals} finding(s)"
        if not reply.lines and (reply.refusals or reply.open_items or reply.omitted_refusals)
        else f"The stage fits {fits} of {len(reply.lines)} provider(s)"
    )
    return Rendered(
        headline=head, lines=lines, next=("catalog_provider_show provider=<one above>",)
    )


def _today_facts(owner: str, summary: str) -> TodayFacts:
    return TodayFacts(owner=owner, summary=summary, group="find_and_author")


# Both catalog checks record the same result when repeated.
CHECK_REPEAT = Repeat(
    by="content",
    returns="The same check result: the contract function keys a check by the "
    "manifest's hash and the result's hash, so composing the same manifest against "
    "the same catalog adds no row. With no workflow id given, the id is derived "
    "from the request id.",
    derives=("workflow_id",),
)

WORKFLOW_VALIDATE = OperationSpec(
    name="workflow_validate",
    title="Validate a workflow (offline)",
    today="validate",
    today_facts=_today_facts(
        "Compiler",
        "Check a workflow manifest's schema, references and expressions without the "
        "catalog. Returns refusals, open items and what was not checked.",
    ),
    mode="read",
    request=ValidateRequest,
    reply=ValidateResult,
    document_field="manifest",
    callers=PEOPLE_AND_AGENTS,
    surfaces=EVERYWHERE,
    summary="Check a workflow manifest's schema, structure and expressions without the catalog.",
    use_when="Fast first pass while writing; runs inside missionctl with no server.",
    field_notes={"manifest": MANIFEST_NOTE},
    effect="reads",
    reply_holds_findings=True,
    render=render_validate,
    resource=MANIFEST,
    local=validate_offline,
    features=FEATURES,
    examples=tuple(
        Example(
            title=f"Validate the seed workflow {name}",
            request={},
            document=f"{SEED}/{name}.yml",
            offline=True,
        )
        for name in SEED_WORKFLOWS
    ),
)

WORKFLOW_COMPOSE = OperationSpec(
    name="workflow_compose",
    title="Compose a workflow (check against the catalog)",
    today="compose",
    today_facts=_today_facts(
        "Draft check",
        "Compose a workflow manifest without launching it: validate it, then compile it "
        "against the catalog. Returns every finding with its manifest line and, when it "
        "passes, the lock. Nothing is sealed or started; launching is submit, a "
        "person's approval, then start.",
    ),
    mode="act",
    request=CheckRequest,
    reply=ComposeReply,
    document_field="manifest",
    callers=PEOPLE_AND_AGENTS,
    surfaces=EVERYWHERE,
    summary="Validate a manifest, then compile it against the catalog and return its lock.",
    use_when="Before launch_submit: the lock it returns is what a launch is held to.",
    field_notes={
        "manifest": MANIFEST_NOTE,
        "workflow_id": "The workflow this is a revision of; leave out for a new workflow.",
    },
    effect="writes",  # records a check result, refusal details and, on a pass, the lock
    refuses=("WORLD_UNAVAILABLE",),
    reply_holds_findings=True,
    render=render_compose,
    resource=MANIFEST,
    stores=("functions.read_catalog_items", "functions.record_check", "functions.record_blob"),
    services=("custody", "provider_table"),
    repeat=CHECK_REPEAT,
    features=("mc.catalog-selection", *FEATURES),
    examples=(
        Example(
            title="Compose the seed workflow delegate-call",
            request={},
            document=f"{SEED}/delegate-call.yml",
        ),
    ),
)

WORKFLOW_CHECK = OperationSpec(
    name="workflow_check",
    title="Check a workflow against the catalog",
    today="check",
    today_facts=_today_facts(
        "Draft check",
        "Compile a workflow manifest against the catalog. Returns refusals, open items, "
        "the forecast and, when it passes, the lock.",
    ),
    mode="act",
    request=CheckRequest,
    reply=CheckReply,
    document_field="manifest",
    callers=PEOPLE_AND_AGENTS,
    surfaces=EVERYWHERE,
    summary="Compile a manifest against the catalog and return its findings and lock.",
    use_when="Before launch_submit: the lock it returns is what a launch is held to.",
    field_notes={
        "manifest": MANIFEST_NOTE,
        "workflow_id": "The workflow this is a revision of; leave out for a new workflow.",
    },
    effect="writes",  # records a check result, refusal details and, on a pass, the lock
    refuses=("WORLD_UNAVAILABLE",),
    reply_holds_findings=True,
    render=render_check,
    resource=MANIFEST,
    stores=("functions.read_catalog_items", "functions.record_check", "functions.record_blob"),
    services=("custody", "provider_table"),
    repeat=CHECK_REPEAT,
    features=("mc.catalog-selection", *FEATURES),
    examples=(
        Example(
            title="Check the seed workflow delegate-call",
            request={},
            document=f"{SEED}/delegate-call.yml",
        ),
    ),
)

WORKFLOW_FIT = OperationSpec(
    name="workflow_fit",
    title="Fit a stage to the providers",
    today="fit",
    today_facts=_today_facts(
        "Provider table",
        "Judge one stage of a draft against every provider, with the refusals compile "
        "would give on each.",
    ),
    mode="read",
    request=FitRequest,
    reply=FitReply,
    document_field="manifest",
    callers=PEOPLE_AND_AGENTS,
    surfaces=EVERYWHERE,
    summary="Judge one stage of a draft against every provider, with the refusals compile would "
    "give on each.",
    use_when="A compile refused a stage on its provider, or you are choosing a provider for it.",
    field_notes={
        "manifest": MANIFEST_NOTE,
        "stage": "The stage's place in the manifest as a pointer, e.g. /workflow/stages/frame.",
        "stamp": "A catalog stamp to hold the answer to; refused if the catalog moved since.",
    },
    constraints={
        "stage": (Length(1, ADDRESS_CHARS),),
    },
    effect="reads",
    refuses=("WORLD_UNAVAILABLE", "CATALOG_STAMP_CHANGED", "STAGE_NOT_FOUND"),
    refuses_compile=True,
    reply_holds_findings=True,
    render=render_fit,
    resource=MANIFEST,
    stores=("functions.read_catalog_items",),
    services=("provider_table",),
    features=FEATURES,
    examples=(
        Example(
            title="Fit the stage `frame` of delegate-call",
            request={"stage": "/workflow/stages/frame"},
            document=f"{SEED}/delegate-call.yml",
        ),
    ),
)

PUBLISH_SUMMARY = (
    "Publish an approved workflow configuration and its typed interface "
    "at an immutable catalog version."
)


def render_published(reply: PublishedWorkflow) -> Rendered:
    """Show the workflow version, content hash and catalog generation."""
    headline = f"Published {reply.ref}" if reply.created else f"{reply.ref} was already published"
    return Rendered(
        headline=headline,
        lines=(f"hash {reply.hash}", f"catalog generation {reply.generation}"),
        next=(f"catalog_describe ref={reply.ref} stamp=<from catalog_orient>",),
    )


WORKFLOW_PUBLISH = OperationSpec(
    name="workflow_publish",
    title="Publish a workflow as a component",
    today="publish_workflow",
    today_facts=TodayFacts(
        owner="Launch gate",
        group=None,
        summary=PUBLISH_SUMMARY,
        surfaces=frozenset({"api"}),
    ),
    mode="act",
    request=PublishWorkflowRequest,
    reply=PublishedWorkflow,
    callers=frozenset({"person"}),
    person_only=True,
    surfaces=frozenset({"api", "cli"}),
    summary=PUBLISH_SUMMARY,
    use_when="A launch of the workflow is approved and others should find and call it.",
    field_notes={
        "ref": "The version to publish at: `workflow:<the workflow's key>@<version>`.",
        "run_id": "A run of this workflow whose launch a person approved.",
        "configuration_hash": "That run's configuration hash, as launch_submit returned it.",
        "description": "What the workflow is for, shown in search.",
        "examples": "Up to 20 worked inputs, each `{name, description, inputs}`.",
        "manifest": "The run's manifest text, byte for byte, so search can show its stages.",
    },
    constraints={
        "ref": (EXACT_WORKFLOW_REF,),
        "configuration_hash": (SHA256_HASH,),
        "description": (Length(0, DESCRIPTION_CHARS),),
        "examples": (Length(0, MAX_EXAMPLES, "items"),),
    },
    effect="writes",
    refuses=(
        "RUN_NOT_PENDING",
        "KIND_NOT_AUTHORED",
        "ITEM_INVALID",
        "ITEM_NOT_FOUND",
        "ITEM_VERSION_EXISTS",
        "WORKFLOW_NAME_MISMATCH",
        "WORKFLOW_MANIFEST_MISMATCH",
    ),
    render=render_published,
    resource=("run", "run_id"),
    stores=(
        "reads.launch_view",
        "functions.catalog_item_granted",
        "functions.put_catalog_item",
        "internal.write_audit_row",
    ),
    services=("custody",),
    repeat=Repeat(
        by="content",
        returns="The same reply with `created: false`; a different workflow at the "
        "same ref is refused ITEM_VERSION_EXISTS.",
    ),
    features=FEATURES,
    examples=(
        Example(
            title="Publish research-review v2",
            request={
                "ref": "workflow:research-review@2",
                "run_id": "0b6f2c1e-58a4-4f2b-9d53-0f6f3c1f7a10",
                "configuration_hash": "sha256:" + "c3d9" * 16,
            },
            reply=PublishedWorkflow(
                ref="workflow:research-review@2",
                hash=Hash("sha256:" + "c3d9" * 16),
                generation="c1f0e9",
                created=True,
            ),
            after=("launch_approve",),
        ),
        Example(
            "A moving ref is refused at the edge",
            {
                "ref": "workflow:research-review@latest",
                "run_id": "0b6f2c1e-58a4-4f2b-9d53-0f6f3c1f7a10",
                "configuration_hash": "sha256:" + "c3d9" * 16,
            },
            expect="REQUEST_INVALID",
            offline=True,
        ),
    ),
)


SPECS = (WORKFLOW_VALIDATE, WORKFLOW_COMPOSE, WORKFLOW_CHECK, WORKFLOW_FIT, WORKFLOW_PUBLISH)
