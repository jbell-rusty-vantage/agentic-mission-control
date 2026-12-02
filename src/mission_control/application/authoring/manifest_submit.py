"""Waiting family launch bindings, subscription setup and admission policies."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, Protocol, runtime_checkable
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from mission_control.application.authoring.manifest_service import (
    ManifestCompilation,
    ManifestPermissionDenied,
)
from mission_control.application.execution.service import (
    REQUIRED_SHARED_BUDGET_DIMENSIONS,
    AdmissionPolicyRegistry,
)
from mission_control.domain.authoring.contracts import EffectiveRunConfiguration, ExactDefinitionRef
from mission_control.domain.authoring.manifest import ManifestIssue
from mission_control.domain.authoring.manifest_lowering import (
    MANIFEST_INPUT_CONTRACT,
    MANIFEST_INVARIANT,
)
from mission_control.domain.authoring.mission_definition import MissionDefinition
from mission_control.domain.composition.chain import ChainResolution
from mission_control.domain.execution.contracts import OperationExecutionRequest
from mission_control.domain.execution.environment_preparation import ReadinessRequirement
from mission_control.domain.policies.contracts import (
    ActorContext,
    BudgetApplicability,
    BudgetDimensionLimit,
    BudgetEnvelope,
    RunRequest,
    VerifiedRunConfiguration,
)
from mission_control.domain.subscriptions.contracts import (
    McpSessionChannel,
    StreamTicketChannel,
    Subscription,
    SubscriptionRequest,
    WebhookChannel,
)

SUBMIT_GRANTS = frozenset({"workflow_run.admit", "mission.author"})
START_GRANTS = frozenset({"workflow_run.start", "mission.start"})
SUBMIT_ISSUER = "mc.manifest_submit.v1"


class ManifestBlocked(Exception):
    """The manifest compiled with blockers (or failed admission); nothing was written."""

    code = "manifest_blocked"

    def __init__(self, compilation: ManifestCompilation | None, issues: Iterable[ManifestIssue]):
        self.compilation = compilation
        self.issues = tuple(issues)
        super().__init__("; ".join(f"{item.code.value}: {item.message}" for item in self.issues))


class ManifestIdempotencyConflict(Exception):
    code = "IDEMPOTENCY_CONFLICT"


class TenantNotProvisioned(Exception):
    """The principal's tenant has no ``mission_control.tenant`` row in this installation (W1 D8).

    Every mission row references its tenant, so a submit would fail on the foreign key. This is
    a deployment provisioning gap (``mission-db tenant-apply``), refused before any write.
    """

    code = "tenant_not_provisioned"


class ManifestStartUnavailable(Exception):
    code = "start_unavailable"


class ManifestStartRefused(Exception):
    """A typed refusal of ``start`` (F1-G2): the run cannot be started by this route as it
    stands; nothing was registered or launched."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


RUN_REQUEST_DEFINITION = "mc.run-request-definition/1"


class SubmitContract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SubmittedMission(SubmitContract):
    mission_key: str
    mission_id: UUID
    revision_id: UUID
    revision_no: int = Field(ge=1)
    family: Literal["StageGraph", "GoalDirected"]
    effective_configuration_digest: str
    run_id: str | None = None
    """The admitted run's run-control identity (the key ``start`` and commands address)."""
    run_uuid: UUID | None = None


class ManifestSubmissionReceipt(SubmitContract):
    """``mc.manifest_submission.v1``: what a submit committed (or found unchanged)."""

    schema_version: Literal["mc.manifest_submission.v1"] = "mc.manifest_submission.v1"
    request_id: str
    manifest_digest: str
    unchanged: bool = False
    chain_id: UUID | None = None
    missions: tuple[SubmittedMission, ...]


@dataclass(frozen=True)
class MissionSubmission:
    """One mission of a submit, compiled (persisted ERC) and verified for admission."""

    mission_key: str
    title: str
    definition: MissionDefinition
    family: Literal["StageGraph", "GoalDirected"]
    effective_configuration_digest: str
    workflow_type_ref: ExactDefinitionRef
    lowering: dict[str, str]
    initial_goal: str | None
    run_request: RunRequest
    verified: VerifiedRunConfiguration
    autostart: bool = True


@dataclass(frozen=True)
class SubmissionPlan:
    request_scope: str
    request_id: str
    actor_ref: str
    manifest_digest: str
    manifest_yaml: str
    resolution: dict[str, Any]
    at: datetime
    missions: tuple[MissionSubmission, ...]
    chain: ChainResolution | None = None
    chain_title: str | None = None


class StartedSubscription(SubmitContract):
    subscription_id: UUID
    events: tuple[str, ...]
    channel: str


class ManifestStartReceipt(SubmitContract):
    """``mc.manifest_start.v1``: the launch receipt and the registered subscriptions."""

    schema_version: Literal["mc.manifest_start.v1"] = "mc.manifest_start.v1"
    run_id: str
    mission_id: UUID
    family: Literal["StageGraph", "GoalDirected"]
    workflow_id: str
    temporal_run_id: str | None = None
    semantic_input_binding_ref: str
    accepted_run_version: int
    subscriptions: tuple[StartedSubscription, ...] = ()
    pending_subscriptions: tuple[str, ...] = ()
    # MO-16: the readiness each launched role's environment must reach before its session
    # starts. A requirement read from the run's sealed templates (`sealed_binding`) cites the
    # declaration digest its `mc.environment_preparation.v1` records carry.
    environment_readiness: tuple[ReadinessRequirement, ...] = ()
    # SPEC-04 §5: the run's `mc.watchers.v1` evaluator, when its definition declares watchers.
    watchers_workflow_id: str | None = None
    # F1-G2: a fork-derived run starts from its source run's manifest submission.
    forked_from_run_id: str | None = None
    fork_request_id: str | None = None


class SubmissionRepository(Protocol):
    async def receipt(self, request_scope: str, actor_ref: str, request_id: str) -> Any: ...

    async def tenant_provisioned(self, request_scope: str) -> bool:
        """Read-only: the scope's tenant has an active ``mission_control.tenant`` row."""
        ...

    async def commit(self, plan: Any) -> Any: ...

    async def run_subscriptions(self, request_scope: str, run_key: str) -> Any: ...

    async def head_run(self, request_scope: str, mission_id: UUID) -> str | None: ...


class LaunchInputPort(Protocol):
    """The admitted run's family input; production prepares it with its semantic binding."""

    async def family_input(
        self,
        *,
        request_scope: str,
        run_id: str,
        family: Literal["StageGraph", "GoalDirected"],
        initial_goal: str | None,
    ) -> dict[str, Any]: ...


@runtime_checkable
class LaunchTemplatesPort(Protocol):
    """A launch input author that also returns the run's sealed launch templates (frozen under
    the run's semantic input binding at its first launch; `ManifestLaunchInputAuthor`)."""

    async def bind(
        self,
        request_scope: str,
        run_id: str,
        *,
        family: Literal["StageGraph", "GoalDirected"],
    ) -> Mapping[str, OperationExecutionRequest]: ...


@dataclass(frozen=True)
class ForkStartSource:
    """The fork that admitted a derived run: its request and the source run it forked."""

    fork_request_id: str
    source_run_id: str


class ForkSourcePort(Protocol):
    """F1-G2: the fork a run was derived by (``None``: the run is no fork-derived run)."""

    async def fork_source(self, request_scope: str, run_id: str) -> ForkStartSource | None: ...


@runtime_checkable
class ForkLaunchInputPort(Protocol):
    """A launch input author that also derives a fork-derived run's family input from its
    source run's manifest submission (``ManifestLaunchInputAuthor``). Returns the input and the
    source run's semantic input binding, whose frozen templates the fork derives from."""

    async def fork_family_input(
        self,
        *,
        request_scope: str,
        run_id: str,
        source_run_id: str,
        fork_request_id: str,
        family: Literal["StageGraph", "GoalDirected"],
    ) -> tuple[dict[str, Any], str]: ...

    async def frozen_templates(
        self, request_scope: str, semantic_input_binding_ref: str
    ) -> Mapping[str, OperationExecutionRequest]: ...


class StoredForkSources:
    """``ForkSourcePort`` over the fork materialization store and fork request repository."""

    def __init__(self, materializations: Any, forks: Any) -> None:
        self._materializations = materializations
        self._forks = forks

    async def fork_source(self, request_scope: str, run_id: str) -> ForkStartSource | None:
        fork = await self._materializations.fork_of_run(request_scope, run_id)
        if fork is None:
            return None
        request = await self._forks.get_request(request_scope, fork.fork_request_id)
        if request is None:
            return None
        return ForkStartSource(
            fork_request_id=fork.fork_request_id, source_run_id=request.source_run_id
        )


class SubscriptionPort(Protocol):
    async def subscribe(
        self, request: SubscriptionRequest, actor: ActorContext
    ) -> Subscription: ...

    async def list(
        self, actor: ActorContext, *, mission_id: UUID | None = None, run_id: UUID | None = None
    ) -> tuple[Subscription, ...]: ...


@dataclass(frozen=True)
class SubmitRequest:
    manifest_yaml: str
    request_id: UUID
    actor: ActorContext
    sponsorship_refs: frozenset[str]
    approval_refs: frozenset[str] = frozenset()


def budget_envelope(configuration: EffectiveRunConfiguration) -> BudgetEnvelope:
    """Hard caps at the compiled ceilings; every shared dimension declared (unbounded unless
    the manifest bounds it); concurrency bounded by the effective authority."""

    ceilings = configuration.effective_authority.budgets.dimensions
    dimensions = []
    for name in sorted(REQUIRED_SHARED_BUDGET_DIMENSIONS | set(ceilings)):
        if name == "concurrency.slots":
            dimensions.append(
                BudgetDimensionLimit(
                    dimension=name,
                    applicability=BudgetApplicability.BOUNDED,
                    hard_cap=configuration.effective_authority.max_concurrency,
                )
            )
        elif name in ceilings:
            dimensions.append(
                BudgetDimensionLimit(
                    dimension=name,
                    applicability=BudgetApplicability.BOUNDED,
                    hard_cap=ceilings[name],
                )
            )
        else:
            dimensions.append(
                BudgetDimensionLimit(dimension=name, applicability=BudgetApplicability.UNBOUNDED)
            )
    return BudgetEnvelope(dimensions=tuple(dimensions))


class StoredManifestBindings:
    """Fork source and subscription binding for pre-step-2 stored manifests."""

    def __init__(
        self,
        request_scope: str,
        fork_sources: ForkSourcePort | None,
        subscriptions: SubscriptionPort | None,
    ) -> None:
        self._scope = request_scope
        self._fork_sources = fork_sources
        self._subscriptions = subscriptions

    async def _fork_of(self, run_id: str, body: Any) -> ForkStartSource | None:
        """F1-G2: the fork of a derived run. A fork admits the derived run with a run-request
        definition, never a MissionDefinition; its manifest is its source run's."""

        if not _run_request_definition(body):
            return None
        if self._fork_sources is None:
            raise ManifestStartRefused(
                "fork_start_unavailable",
                f"run {run_id} holds a run-request definition and no fork source is composed",
            )
        fork = await self._fork_sources.fork_source(self._scope, run_id)
        if fork is None:
            raise ManifestStartRefused(
                "not_a_manifest_run",
                f"run {run_id} was admitted as a run request, not from a manifest or a fork of "
                "one; start it with the governed launch",
            )
        return fork

    async def _register_subscriptions(
        self, definition: MissionDefinition, run_uuid: UUID, actor: ActorContext
    ) -> tuple[tuple[StartedSubscription, ...], tuple[str, ...]]:
        declared = definition.policies.subscriptions
        if not declared:
            return (), ()
        if self._subscriptions is None:
            return (), tuple(",".join(item.events) for item in declared)
        reader = actor.model_copy(update={"permissions": actor.permissions | {"workflow_run.read"}})
        existing = await self._subscriptions.list(reader, run_id=run_uuid)
        started: list[StartedSubscription] = []
        pending: list[str] = []
        for index, item in enumerate(declared):
            channel = _channel(item.channel, run_uuid, index)
            if channel is None:
                pending.append(",".join(item.events))
                continue
            match = next(
                (
                    sub
                    for sub in existing
                    if tuple(sub.filters.event_types) == tuple(item.events)
                    and sub.channel.kind == channel.kind
                ),
                None,
            )
            subscription = match or await self._subscriptions.subscribe(
                SubscriptionRequest(
                    target="run",
                    target_id=run_uuid,
                    events=tuple(item.events),
                    node_keys=tuple(item.node_keys),
                    channel=channel,
                ),
                reader,
            )
            started.append(
                StartedSubscription(
                    subscription_id=subscription.subscription_id,
                    events=tuple(item.events),
                    channel=channel.kind,
                )
            )
        return tuple(started), tuple(pending)


def _channel(
    channel: Any, run_uuid: UUID, index: int
) -> StreamTicketChannel | McpSessionChannel | WebhookChannel | None:
    if channel == "stream":
        return StreamTicketChannel(ticket_id=f"manifest:{run_uuid}:{index}")
    if channel == "mcp":
        return McpSessionChannel(session_ref=f"manifest:{run_uuid}:{index}")
    webhook = getattr(channel, "webhook", None)
    secret_ref = getattr(channel, "secret_ref", None)
    if webhook is None or secret_ref is None:
        return None  # a webhook without a secret reference cannot be signed
    return WebhookChannel(url=webhook, secret_ref=secret_ref)


def _run_request_definition(body: Any) -> bool:
    return isinstance(body, dict) and body.get("contract") == RUN_REQUEST_DEFINITION


__all__ = [
    "ManifestBlocked",
    "ManifestIdempotencyConflict",
    "ManifestPermissionDenied",
    "ManifestStartReceipt",
    "ManifestStartRefused",
    "ManifestStartUnavailable",
    "StoredForkSources",
    "SubmitRequest",
    "register_manifest_admission_policies",
]


def _manifest_input(request: RunRequest, configuration: VerifiedRunConfiguration) -> str | None:
    """A manifest-lowered Workflow Type admits only runs a manifest submit produced."""

    del configuration
    if not any(ref.startswith("manifest:sha256:") for ref in request.admission_evidence_refs):
        return "manifest runs are admitted only through a Mission Manifest submit"
    return None


def _manifest_invariant(request: RunRequest, configuration: VerifiedRunConfiguration) -> str | None:
    del request, configuration
    return None  # invariants are compiled into the definition and its Compiled Program


def register_manifest_admission_policies(registry: AdmissionPolicyRegistry) -> None:
    """Register the admission contract of manifest-lowered Workflow Types (idempotent)."""

    for contract_ref, validator in (
        (MANIFEST_INPUT_CONTRACT, _manifest_input),
        (MANIFEST_INVARIANT, _manifest_invariant),
    ):
        try:
            registry.register(contract_ref, validator)
        except ValueError:
            continue  # already composed
