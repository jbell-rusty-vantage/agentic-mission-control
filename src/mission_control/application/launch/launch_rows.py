"""Tenant-scoped row contract used by the Launch gate."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from mission_control.domain.engine.canonical_json import Hash
from mission_control.domain.engine.compiler.compile_types import GraphIR
from mission_control.domain.engine.compiler.findings import Refusal
from mission_control.domain.engine.scheduler.state import RunId
from mission_control.domain.engine.sealed_plan import InputRef
from mission_control.domain.launch.launch_types import (
    Answer,
    ApprovalId,
    ApprovalKind,
    ApprovalState,
    EffectiveRunConfiguration,
    LaunchDecisionId,
    LaunchDecisionKind,
    RevokePrincipalReply,
    WorkflowId,
)
from mission_control.domain.surface.edge_types import CallContext, JsonValue, PrincipalId, TenantId


@dataclass(frozen=True)
class LaunchScope:
    tenant: TenantId
    application: str


def scope_of(call: CallContext) -> LaunchScope:
    return LaunchScope(call.tenant, call.application)


class LaunchRows(Protocol):
    async def previous_export(
        self, scope: LaunchScope, workflow_id: WorkflowId, reader: PrincipalId, export: str
    ) -> InputRef | None: ...

    async def record_workspace(
        self, scope: LaunchScope, source: UUID, reader: UUID
    ) -> JsonValue: ...

    async def launch_view(self, scope: LaunchScope, run_id: RunId) -> LaunchView | None: ...
    async def approval_view(
        self, scope: LaunchScope, approval_id: ApprovalId
    ) -> ApprovalView | None: ...
    async def last_approved_configuration(
        self, scope: LaunchScope, workflow_id: WorkflowId, person: PrincipalId
    ) -> Hash | None: ...
    async def seal(
        self, scope: LaunchScope, seal: SealArguments, call: CallContext
    ) -> SealResult | Refusal: ...
    async def record_approval(
        self,
        scope: LaunchScope,
        approval_id: ApprovalId,
        answer: Answer,
        configuration_hash: Hash,
        plan_hash: Hash,
        renderer_version: int,
        lapses_at: datetime,
        call: CallContext,
    ) -> ApprovalView | Refusal: ...
    async def revoke_approval(
        self, scope: LaunchScope, approval_id: ApprovalId, reason: str | None, call: CallContext
    ) -> ApprovalView | Refusal: ...
    async def start_run(
        self, scope: LaunchScope, run_id: RunId, call: CallContext
    ) -> StartResult | Refusal: ...
    async def revoke_principal(
        self, scope: LaunchScope, principal: PrincipalId, call: CallContext
    ) -> RevokePrincipalReply: ...


class ShortCodeTaken(Exception): ...


@dataclass(frozen=True)
class SealArguments:
    run_id: RunId
    approval_id: ApprovalId
    short_code: str
    owner: PrincipalId
    config: EffectiveRunConfiguration
    document_hash: Hash
    plan_hash: Hash
    renderer_version: int
    check_result: UUID
    blobs: tuple[Hash, ...]
    parent_run_id: RunId | None
    root_run_id: RunId
    graph: GraphIR
    lapses_at: datetime
    audit_inputs: Mapping[str, JsonValue]


@dataclass(frozen=True)
class SealResult:
    run_id: RunId
    approval_id: ApprovalId
    short_code: str
    configuration_hash: Hash
    plan_hash: Hash
    created: bool


@dataclass(frozen=True)
class LaunchView:
    run_id: RunId
    workflow_id: WorkflowId
    run_status: str
    run_result: str | None
    configuration_hash: Hash
    stable_hash: Hash
    per_run_hash: Hash
    document_hash: Hash
    plan_hash: Hash
    renderer_version: int
    approval_id: ApprovalId | None
    approval_state: ApprovalState | None
    approval_stored_state: ApprovalState | None
    approval_hash: Hash | None
    short_code: str | None
    opened_at: datetime | None
    lapses_at: datetime | None
    answer: Answer | None
    answered_by: PrincipalId | None
    answered_at: datetime | None
    used_at: datetime | None
    revoked_by: PrincipalId | None
    revoked_at: datetime | None
    decision_id: LaunchDecisionId | None
    decision_kind: LaunchDecisionKind | None
    sponsor: PrincipalId | None


@dataclass(frozen=True)
class ApprovalView:
    approval_id: ApprovalId
    kind: ApprovalKind
    state: ApprovalState
    stored_state: ApprovalState
    run_id: RunId | None
    workflow_id: WorkflowId
    configuration_hash: Hash | None
    plan_hash: Hash
    renderer_version: int
    short_code: str
    opened_at: datetime
    lapses_at: datetime
    answered_by: PrincipalId | None
    answered_at: datetime | None
    answer: Answer | None
    used_at: datetime | None
    revoked_by: PrincipalId | None
    revoked_at: datetime | None


@dataclass(frozen=True)
class StartResult:
    run_id: RunId
    decision_id: LaunchDecisionId
    decision_kind: LaunchDecisionKind
    sponsor: PrincipalId
    status: str
    started_at: datetime
    repeated: bool
