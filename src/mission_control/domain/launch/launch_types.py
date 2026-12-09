"""The shared values and starting limits of launch (04, 7.1)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Literal, NewType
from uuid import UUID

from mission_control.domain.engine.canonical_json import Hash
from mission_control.domain.engine.compiler.compile_types import Address, Layer
from mission_control.domain.engine.compiler.manifest_types import Ref
from mission_control.domain.engine.scheduler.state import RunId
from mission_control.domain.engine.sealed_plan import InputRef
from mission_control.domain.surface.edge_types import JsonValue, PrincipalId

WorkflowId = NewType("WorkflowId", UUID)
ApprovalId = NewType("ApprovalId", UUID)
LaunchDecisionId = NewType("LaunchDecisionId", UUID)
ApprovalKind = Literal["one_start", "standing"]
OneStartState = Literal["pending", "approved", "used", "lapsed", "revoked"]
StandingState = Literal["pending", "active", "lapsed", "revoked"]
ApprovalState = Literal["pending", "approved", "used", "active", "lapsed", "revoked"]
Answer = Literal["yes", "no"]
LaunchDecisionKind = Literal["person", "policy", "standing", "covered", "override"]
ChangeKind = Literal[
    "keys",
    "hosts",
    "effects",
    "publication_targets",
    "providers_and_models",
    "budget",
    "data_class",
]
ChangeResult = Literal["narrower", "equal", "wider"]
ItemChange = Literal["added", "removed", "raised", "lowered"]
PlanSection = Literal[
    "changed",
    "brief",
    "stages",
    "leaves",
    "budget_and_forecast",
    "rules_and_hooks",
    "schedule",
    "hash",
]

SHORT_CODE_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
SHORT_CODE_LENGTH = 8
RENDERER_VERSION = 1
PENDING_LIFE = timedelta(days=30)
ONE_START_LIFE = timedelta(hours=24)
STANDING_LIFE = timedelta(days=90)
CLOCK_TOLERANCE = timedelta(seconds=60)
CONFIGURATION_VERSION = "1.0"
PLAN_READ_DEFAULT = 8_000
PLAN_READ_MAX = 32_000


@dataclass(frozen=True)
class ProviderPin:
    ref: Ref
    pin: str


@dataclass(frozen=True)
class StageSeal:
    kind: str
    provider: ProviderPin | None
    model: Ref | None
    configuration_hash: Hash | None
    set_by: Mapping[str, Layer]


@dataclass(frozen=True)
class StablePart:
    workflow_id: WorkflowId
    manifest_hash: Hash
    lock_hash: Hash
    graph_hash: Hash
    compile_product_hash: Hash
    forecast_hash: Hash | None
    stages: Mapping[Address, StageSeal]
    ceilings: Mapping[str, int]
    fail_fast: bool
    data_class: str | None
    scheduler: str
    publication_targets: Mapping[str, str] | None = field(
        default=None, metadata={"canonical_default": True, "omit_default": True}
    )
    # 10, 7.4 (R-10-63): every secret and host the run's stages name, sorted; never a value.
    secrets: tuple[str, ...] = field(
        default=(), metadata={"canonical_default": True, "omit_default": True}
    )
    hosts: tuple[str, ...] = field(
        default=(), metadata={"canonical_default": True, "omit_default": True}
    )


@dataclass(frozen=True)
class SealedEngineValues:
    scope_width: int
    silence_bound_s: int
    reconcile_interval_s: int
    admission_batch: int
    fairness: Literal["by_address"]


@dataclass(frozen=True)
class Versions:
    release: str
    contract_version: str
    provider_pins: Mapping[str, str]


@dataclass(frozen=True)
class PerRunPart:
    run_id: RunId
    inputs: tuple[InputRef, ...]
    date: str
    sealed: SealedEngineValues
    versions: Versions
    memory_enabled: bool = field(
        default=True, metadata={"omit_default": True, "canonical_default": True}
    )


@dataclass(frozen=True)
class ConfigurationHashes:
    stable_hash: Hash
    per_run_hash: Hash
    hash: Hash


@dataclass(frozen=True)
class EffectiveRunConfiguration:
    version: str
    stable: StablePart
    per_run: PerRunPart
    hashes: ConfigurationHashes


@dataclass(frozen=True)
class ApprovalFacts:
    approval_id: ApprovalId
    stored_state: ApprovalState
    lapses_at: datetime
    configuration_hash: Hash
    answer: Answer | None


@dataclass(frozen=True)
class ChangeItem:
    item: str
    change: ItemChange
    old: JsonValue
    new: JsonValue


@dataclass(frozen=True)
class ChangedLine:
    kind: ChangeKind
    result: ChangeResult
    items: tuple[ChangeItem, ...]
    first_approval: bool


@dataclass(frozen=True)
class PlanStage:
    address: Address
    kind: str
    provider: Ref | None
    model: Ref | None
    new: tuple[Literal["provider", "model"], ...]


@dataclass(frozen=True)
class ForecastLine:
    forecast_hash: Hash


@dataclass(frozen=True)
class HashLine:
    configuration_hash: Hash
    short: str


@dataclass(frozen=True)
class LaunchPlan:
    renderer_version: int
    configuration_hash: Hash
    changed: tuple[ChangedLine, ...]
    brief: tuple[JsonValue, ...]
    stages: tuple[PlanStage, ...]
    leaves: tuple[JsonValue, ...]
    budget_and_forecast: tuple[ForecastLine, ...]
    rules_and_hooks: tuple[JsonValue, ...]
    schedule: tuple[JsonValue, ...]
    hash: tuple[HashLine, ...]


@dataclass(frozen=True)
class LaunchSettings:
    installation: str
    api_url: str
    release: str
    contract_version: str
    scheduler: str


@dataclass(frozen=True)
class SubmitRequest:
    manifest: bytes
    workflow_id: WorkflowId
    lock_hash: Hash
    inputs: Mapping[str, JsonValue] = field(default_factory=dict)
    record_source: UUID | None = None
    memory_enabled: bool = True


@dataclass(frozen=True)
class SubmitReply:
    run_id: RunId
    workflow_id: WorkflowId
    approval_id: ApprovalId
    approval_state: ApprovalState
    configuration_hash: Hash
    plan_hash: Hash
    plan_lines: Mapping[PlanSection, int]
    changed: tuple[ChangedLine, ...]
    link: str
    short_code: str


@dataclass(frozen=True)
class ShowLaunchPlanRequest:
    run_id: RunId
    sections: tuple[PlanSection, ...] = ()
    max_chars: int = PLAN_READ_DEFAULT


@dataclass(frozen=True)
class LeftOut:
    section: PlanSection
    lines: int


@dataclass(frozen=True)
class ShowLaunchPlanReply:
    run_id: RunId
    configuration_hash: Hash
    plan_hash: Hash
    renderer_version: int
    size: int
    left_out: tuple[LeftOut, ...]
    changed: tuple[ChangedLine, ...] | None
    brief: tuple[JsonValue, ...] | None
    stages: tuple[PlanStage, ...] | None
    leaves: tuple[JsonValue, ...] | None
    budget_and_forecast: tuple[ForecastLine, ...] | None
    rules_and_hooks: tuple[JsonValue, ...] | None
    schedule: tuple[JsonValue, ...] | None
    hash: tuple[HashLine, ...] | None


@dataclass(frozen=True)
class ShowApprovalRequest:
    approval_id: ApprovalId


@dataclass(frozen=True)
class ShowApprovalReply:
    approval_id: ApprovalId
    kind: ApprovalKind
    state: ApprovalState
    short_code: str
    link: str
    run_id: RunId | None
    configuration_hash: Hash | None
    plan_hash: Hash
    renderer_version: int
    lapses_at: datetime
    answer: Answer | None
    answered_by: PrincipalId | None
    answered_at: datetime | None


@dataclass(frozen=True)
class ApproveRequest:
    approval_id: ApprovalId
    answer: Answer
    configuration_hash: Hash
    plan_hash: Hash
    renderer_version: int


@dataclass(frozen=True)
class ApproveReply:
    approval_id: ApprovalId
    state: ApprovalState
    answered_at: datetime
    lapses_at: datetime


@dataclass(frozen=True)
class RevokeApprovalRequest:
    approval_id: ApprovalId
    reason: str | None = None


@dataclass(frozen=True)
class RevokeApprovalReply:
    approval_id: ApprovalId
    state: Literal["revoked"]
    revoked_at: datetime


@dataclass(frozen=True)
class PublishWorkflowRequest:
    ref: str
    run_id: RunId
    configuration_hash: Hash
    description: str | None = None
    examples: tuple[Mapping[str, JsonValue], ...] = ()
    # The sealed manifest's text, held to its `manifest_hash`: the published workflow then carries
    # it as a worked example, and search indexes its stages' activation, bindings and contracts.
    manifest: str | None = None


@dataclass(frozen=True)
class PublishedWorkflow:
    ref: str
    hash: Hash
    generation: str
    created: bool


@dataclass(frozen=True)
class StartRequest:
    run_id: RunId


@dataclass(frozen=True)
class StartReply:
    run_id: RunId
    decision_id: LaunchDecisionId
    decision_kind: LaunchDecisionKind
    sponsor: PrincipalId
    already_active: bool
    workflow: Literal["started", "already_started"]


@dataclass(frozen=True)
class RevokePrincipalRequest:
    principal_id: PrincipalId


@dataclass(frozen=True)
class RevokePrincipalReply:
    principal_id: PrincipalId
    found: bool
    revoked_at: datetime | None
