"""Deterministic, tenant-scoped identities of launch acts (04, 7.2)."""

from typing import cast
from uuid import UUID, uuid5

from mission_control.domain.authoring.identity import stable_id
from mission_control.domain.engine.scheduler.state import RunId
from mission_control.domain.launch.launch_types import ApprovalId, LaunchDecisionId
from mission_control.domain.surface.edge_types import PrincipalId, TenantId

ENGINE_SUBJECT = "service:engine"


def run_id_for(tenant: TenantId, request_id: str) -> RunId:
    return RunId(uuid5(tenant, "run/" + request_id))


def approval_id_for(tenant: TenantId, request_id: str) -> ApprovalId:
    return ApprovalId(uuid5(tenant, "approval/" + request_id))


def audit_row_id_for(tenant: TenantId, operation: str, request_id: str) -> UUID:
    return uuid5(tenant, f"audit/{operation}/{request_id}")


def decision_id_for(tenant: TenantId, run_id: RunId) -> LaunchDecisionId:
    return LaunchDecisionId(uuid5(tenant, f"decision/{run_id}"))


def agent_principal_id_for(tenant: TenantId, name: str) -> PrincipalId:
    return PrincipalId(uuid5(tenant, "agent:" + name))


def engine_principal_id_for(tenant: TenantId) -> PrincipalId:
    return PrincipalId(uuid5(tenant, ENGINE_SUBJECT))


def run_identity_for(request_scope: str, idempotency_issuer: str, request_id: str) -> str:
    """The persisted identity of a run admitted through the waiting execution service."""
    if not request_scope or not idempotency_issuer or not request_id:
        raise ValueError("run identity inputs must be non-empty")
    return cast(str, stable_id("run", request_scope, idempotency_issuer, request_id))
