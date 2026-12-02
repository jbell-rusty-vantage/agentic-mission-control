"""The shared values and starting limits of launch (04, 7.1)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal, NewType
from uuid import UUID

from mission_control.domain.engine.canonical_json import Hash
from mission_control.domain.engine.compiler.compile_types import Address, Layer
from mission_control.domain.engine.compiler.manifest_types import DeclaredFact, Ref
from mission_control.domain.engine.scheduler.state import RunId
from mission_control.domain.engine.sealed_plan import InputRef
from mission_control.domain.surface.edge_types import JsonValue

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
class StandInItem:
    ref: Ref
    body: Mapping[str, JsonValue]


@dataclass(frozen=True)
class StandInOutput:
    name: str
    form: str
    media_type: str | None
    required: bool
    standard: bool
    schema: StandInItem | None
    facts: tuple[DeclaredFact, ...]


@dataclass(frozen=True)
class StageStandIn:
    provider: str
    model: StandInItem
    instruction: str
    outputs: tuple[StandInOutput, ...]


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
