"""The types of 03's section 7.6 that the compiler, the Contract resolver and their callers share.

The manifest as declared is `manifest_types`; the findings are `findings`; the Expression
evaluator's types are its own (`mission_control.domain.engine.expressions`).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Literal, NewType

from mission_control.domain.engine.canonical_json import Hash
from mission_control.domain.engine.compiler.findings import (
    DraftFinding,
    FailureKind,
    FindingList,
    OpenItem,
    Refusal,
    Warning,  # noqa: A004 (5.9's name)
)
from mission_control.domain.engine.compiler.manifest_types import (
    DeclaredFact,
    Form,
    JoinRule,
    JsonPointer,
    NeedDecl,
    Placement,
    Ref,
    RouteMode,
    Severity,
    StageDecl,
)
from mission_control.domain.engine.expressions import CelProgram, FactType

Address = NewType("Address", str)  # the stage keys from the top container down, joined by `/`
TenantId = NewType("TenantId", str)  # 01's, as the compiler carries it
PrincipalId = NewType("PrincipalId", str)  # 01's, as the compiler carries it

CompileMode = Literal["draft", "locked"]
CellLevel = Literal["native", "emulated", "absent"]
ProofState = Literal["not_read", "documented", "implemented", "tested", "integrated", "qualified"]
Stability = Literal["ga", "beta", "preview"]
# The stabilities a `qualified` cell may still have that are a line on the launch plan (11.2).
UNSTABLE: tuple[Stability, ...] = ("beta", "preview")
ItemState = Literal["active", "retired", "revoked"]
Layer = Literal[
    "built_in",
    "instruction_part",
    "agent_profile",
    "harness_profile",
    "workflow_profile",
    "contract_profile",
    "transfer_profile",
    "workflow",
    "host_stage",
    "stage",
]
CheckPhase = Literal["compile", "cells", "forecast"]
EdgeKind = Literal["binding", "after", "route"]
BindingForm = Literal["from", "from_any", "collect"]
NeedKind = Literal["catalog_item", "provider", "lookup"]


# Layers
@dataclass(frozen=True)
class EffectiveValue:
    value: object
    set_by: Layer
    dropped: Sequence[str] = ()


@dataclass(frozen=True)
class LayerValues:
    values: Mapping[str, EffectiveValue]


# Contract resolver
@dataclass(frozen=True)
class Schema:
    ref: Ref
    hash: Hash
    document: Mapping[str, object]


@dataclass(frozen=True)
class ContractProfile:
    ref: Ref
    hash: Hash
    fields: Mapping[str, object]


@dataclass(frozen=True)
class TransferProfile:
    ref: Ref
    hash: Hash
    inline_limit_bytes: int
    largest_digest_bytes: int
    largest_index_line_bytes: int


@dataclass(frozen=True)
class ResolvedCheck:
    use: Ref
    hash: Hash
    params: Mapping[str, object]
    severity: Severity


@dataclass(frozen=True)
class ResolvedOutputContract:
    stage: Address
    name: str
    profile: Ref | None
    form: Form
    schema: Schema | None
    media_type: str | None
    required: bool
    max_bytes: int | None
    checks: Sequence[ResolvedCheck]
    digest: Mapping[str, object]
    facts: Sequence[DeclaredFact]
    requires: Sequence[Mapping[str, object]]
    set_by: Mapping[str, Layer]
    standard: bool = False
    content_type: str | None = field(default=None, metadata={"canonical_default": True})
    array_valued_rows: bool = field(
        default=False, metadata={"canonical_default": True, "omit_default": True}
    )


@dataclass(frozen=True)
class ResolvedOutputs:
    stage: Address
    outputs: Mapping[str, ResolvedOutputContract]
    findings: Sequence[DraftFinding]  # refusals and open items, as drafts


@dataclass(frozen=True)
class StageAt:
    address: Address
    where: JsonPointer
    skip: frozenset[str]


@dataclass(frozen=True)
class NeedSource:
    source: str
    promise: ResolvedOutputContract | None


@dataclass(frozen=True)
class Need:
    consumer: Address
    binding: str
    where: JsonPointer
    binding_form: BindingForm
    sources: Sequence[NeedSource]
    select: JsonPointer | None
    fields: Sequence[str]
    form: str | None
    facts: Sequence[str]
    max_bytes: int | None
    placement: Placement | None
    required: bool
    opened: bool | None = field(
        default=None, metadata={"canonical_default": True, "omit_default": True}
    )
    all_pages: bool | None = field(
        default=None, metadata={"canonical_default": True, "omit_default": True}
    )
    registered_by: str | None = field(
        default=None, metadata={"canonical_default": True, "omit_default": True}
    )
    sections: Sequence[str] = field(
        default=(), metadata={"canonical_default": True, "omit_default": True}
    )


@dataclass(frozen=True)
class Cell:
    name: str
    level: CellLevel
    proof_state: ProofState
    guarantee: bool
    enforcement: str | None
    stability: Stability
    limit: int | None


@dataclass(frozen=True)
class ProviderCells:
    provider: Ref
    pin: str
    cells: Mapping[str, Cell]


@dataclass(frozen=True)
class EdgeConsumer:
    stage: Address
    kind: str
    cells: ProviderCells | None
    inline_limit_bytes: int | None
    provider_where: JsonPointer
    # The stage's own pointer, which the `fit` remedy names; no address gives it (reading 28).
    stage_where: JsonPointer
    model: Mapping[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class EdgeResult:
    planned: Placement | None
    workable: Sequence[Placement]
    findings: Sequence[DraftFinding]  # refusals and warnings, as drafts


@dataclass(frozen=True)
class ProviderSchemaSubset:
    provider: Ref
    keywords: frozenset[str]


@dataclass(frozen=True)
class LoweredSchema:
    provider: Ref
    source: Hash
    document: Mapping[str, object]
    dropped: Sequence[JsonPointer]


# The world and the lock
@dataclass(frozen=True)
class CatalogItem:
    ref: Ref
    hash: Hash
    state: ItemState
    admitted: bool
    runnable: bool
    granted: bool
    body: Mapping[str, object]
    tool_definitions: Mapping[str, object] | None = None
    footprint: Mapping[str, object] | None = None


@dataclass(frozen=True)
class CatalogSlice:
    generation: str
    resolved: Mapping[Ref, Ref | None]
    items: Mapping[Ref, CatalogItem]


@dataclass(frozen=True)
class ProviderTableSlice:
    version: str
    cells: Mapping[str, ProviderCells | None]
    subsets: Mapping[str, ProviderSchemaSubset] = field(default_factory=dict)


@dataclass(frozen=True)
class LockEntry:
    written: Ref
    exact: Ref
    hash: Hash
    tool_definitions: Mapping[str, object] | None = None
    footprint: Mapping[str, object] | None = None


@dataclass(frozen=True)
class Lock:
    hash: Hash
    entries: Mapping[Ref, LockEntry]


@dataclass(frozen=True)
class WorldNeed:
    kind: NeedKind
    ref: str | None
    lookup: str | None = None
    key: str | None = None


@dataclass(frozen=True)
class WorldRead:
    release: str
    catalog_generation: str
    provider_table_version: str


@dataclass(frozen=True)
class CompileWorld:
    tenant: TenantId
    owner: PrincipalId
    release: str
    catalog: CatalogSlice | None
    lock: Lock | None
    current: CatalogSlice | None
    items: Mapping[Hash, CatalogItem]
    asked: frozenset[Ref]
    provider_table: ProviderTableSlice
    lookups: Mapping[str, Mapping[str, object | None]]
    read_at: WorldRead


# The compiler's product
@dataclass(frozen=True)
class Edge:
    kind: EdgeKind
    source: Address
    target: Address
    where: JsonPointer


@dataclass(frozen=True)
class ResolvedStage:
    document: Hash
    address: Address
    where: JsonPointer
    decl: StageDecl
    expanded_from: JsonPointer | None
    environment: LayerValues
    opens_session: bool
    provider: Ref | None
    needs: Sequence[Need]
    outputs: ResolvedOutputs
    placements: Mapping[str, Sequence[Placement | None]]
    programs: Mapping[JsonPointer, CelProgram]
    whole: bool


@dataclass(frozen=True)
class ResolvedGraph:
    document: Hash
    stages: Mapping[Address, ResolvedStage]
    edges: Sequence[Edge]
    lock: Lock | None
    workflow: LayerValues
    inputs: ResolvedOutputs
    programs: Mapping[JsonPointer, CelProgram]
    workflow_fields: Mapping[str, object] = field(
        default_factory=dict, metadata={"canonical_default": True}
    )


@dataclass(frozen=True)
class WorkflowInputType:
    form: str
    schema: str | None


@dataclass(frozen=True)
class GraphBinding:
    name: str
    form: BindingForm
    sources: Sequence[str]
    select: JsonPointer | None
    required: bool
    placements: Sequence[Placement | None]
    needs: NeedDecl | None = field(
        default=None, metadata={"canonical_default": True, "omit_default": True}
    )
    input_types: Mapping[str, WorkflowInputType] = field(
        default_factory=dict, metadata={"canonical_default": True, "omit_default": True}
    )


@dataclass(frozen=True)
class GraphRoute:
    mode: RouteMode
    branches: Sequence[tuple[CelProgram, Sequence[Address]]]
    otherwise: Sequence[Address]


@dataclass(frozen=True)
class GraphStage:
    address: Address
    kind: str
    kind_fields: Mapping[str, object]
    environment: LayerValues
    expanded_from: JsonPointer | None
    join: JoinRule
    incoming: Sequence[Edge]
    bindings: Sequence[GraphBinding]
    when: CelProgram | None
    routes: Sequence[GraphRoute]
    attempts: int
    on_reject: str | Mapping[str, str] | None
    on_fail: str | Mapping[str, str] | None
    outputs: Sequence[ResolvedOutputContract]
    programs: Mapping[JsonPointer, CelProgram]
    children: Sequence[Address]
    serves: Sequence[str] = field(
        default=(), metadata={"canonical_default": True, "omit_default": True}
    )


@dataclass(frozen=True)
class GraphPublication:
    target: str
    pin: str
    effect: str
    effect_hash: str
    claims: str | None
    changed_only: bool


@dataclass(frozen=True)
class GraphExport:
    name: str
    source: Address
    output: str
    form: Form
    required: bool
    after: tuple[Address, ...] = field(
        default=(), metadata={"canonical_default": True, "omit_default": True}
    )
    publish: tuple[GraphPublication, ...] = field(
        default=(), metadata={"canonical_default": True, "omit_default": True}
    )


@dataclass(frozen=True)
class GraphIR:
    manifest_version: int
    workflow_key: str
    stages: Mapping[Address, GraphStage]
    order: Sequence[Address]
    programs: Mapping[JsonPointer, CelProgram]
    fail_fast: bool
    ceilings: Mapping[str, int]
    hash: Hash
    exports: Sequence[GraphExport] = field(
        default=(), metadata={"canonical_default": True, "omit_default": True}
    )


@dataclass(frozen=True)
class TransferRow:
    consumer: Address
    binding: str
    source: str
    form: str
    promised_bytes: int
    placement: Placement | None


@dataclass(frozen=True)
class CompileResult:
    refusals: Sequence[Refusal]
    open_items: Sequence[OpenItem]
    warnings: Sequence[Warning]
    resolved: ResolvedGraph | None
    graph: GraphIR | None
    lock: Lock | None
    transfer_table: Sequence[TransferRow]


@dataclass(frozen=True)
class SourceLocation:
    """Where a finding's pointer lands in the manifest's text: 1-based line and column, and
    whether that is the node itself (`exact`) or its nearest written ancestor."""

    pointer: JsonPointer
    line: int
    column: int
    exact: bool


@dataclass(frozen=True)
class ValidateResult:
    refusals: tuple[Refusal, ...]
    open_items: tuple[OpenItem, ...]
    not_checked: tuple[str, ...]
    locations: tuple[SourceLocation, ...] = ()


@dataclass(frozen=True)
class ForecastFindings:
    refusals: Sequence[Refusal]
    warnings: Sequence[Warning]


@dataclass(frozen=True)
class StageCellsResult:
    refusals: Sequence[Refusal]
    warnings: Sequence[Warning]
    placements: Mapping[str, Sequence[Placement | None]]
    workable: Mapping[str, Sequence[Sequence[Placement]]]


@dataclass(frozen=True)
class CodeEntry:
    code: str
    list: FindingList
    owner: str
    reasons: Sequence[str]
    kind: FailureKind | None
    retry_safe: bool | None
    meaning: str
    what_to_change: str


@dataclass(frozen=True)
class KindEntry:
    kind: str
    owner: str
    has_runtime: bool


@dataclass(frozen=True)
class FragmentReference:
    pointer: str
    to: Literal["stage", "output", "catalog_item"]


@dataclass(frozen=True)
class FragmentExpression:
    pointer: str
    reads: Literal["scope", "body", "roots"]
    roots: Mapping[str, FactType] = field(default_factory=dict)
