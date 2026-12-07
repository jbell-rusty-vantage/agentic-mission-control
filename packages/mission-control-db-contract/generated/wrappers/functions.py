"""A wrapper for each contract function: one scoped call. Generated; never edited."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from mission_control.adapters.postgres.scope import (
    LoginPool,
    Scope,
    call_function,
    call_installation_function,
)

JsonValue = Any


async def append_entries(
    pool: LoginPool,
    scope: Scope,
    p_run_id: UUID | None,
    p_unit_address: str | None,
    p_attempt: int | None,
    p_session: int | None,
    p_sub: str | None,
    p_batch_id: UUID | None,
    p_batch: JsonValue | None,
) -> Any:
    """functions/append_entries.sql."""
    return await call_function(
        pool,
        scope,
        "append_entries",
        (p_run_id, p_unit_address, p_attempt, p_session, p_sub, p_batch_id, p_batch),
    )


async def apply_decisions(
    pool: LoginPool,
    scope: Scope,
    p_run_id: UUID | None,
    p_scope: str | None,
    p_tick_id: UUID | None,
    p_loaded_position: int | None,
    p_decisions: JsonValue | None,
    p_plans: JsonValue | None,
    p_record: JsonValue | None,
) -> Any:
    """functions/apply_decisions.sql."""
    return await call_function(
        pool,
        scope,
        "apply_decisions",
        (p_run_id, p_scope, p_tick_id, p_loaded_position, p_decisions, p_plans, p_record),
    )


async def approval_effective_state(
    pool: LoginPool,
    scope: Scope,
    p_kind: str | None,
    p_state: str | None,
    p_lapses_at: datetime | None,
    p_at: datetime | None,
) -> Any:
    """functions/approval_effective_state.sql."""
    return await call_function(
        pool, scope, "approval_effective_state", (p_kind, p_state, p_lapses_at, p_at)
    )


async def approve_item_definitions(
    pool: LoginPool,
    scope: Scope,
    p_tenant_id: UUID | None,
    p_ref: str | None,
    p_tool_definitions: JsonValue | None,
    p_definitions_hash: str | None,
    p_audit_id: UUID | None,
    p_subject_id: UUID | None,
    p_actor_chain: JsonValue | None,
    p_authority: JsonValue | None,
    p_request_id: str | None,
) -> Any:
    """functions/approve_item_definitions.sql."""
    return await call_function(
        pool,
        scope,
        "approve_item_definitions",
        (
            p_tenant_id,
            p_ref,
            p_tool_definitions,
            p_definitions_hash,
            p_audit_id,
            p_subject_id,
            p_actor_chain,
            p_authority,
            p_request_id,
        ),
    )


async def catalog_item_granted(
    pool: LoginPool,
    scope: Scope,
    p_tenant_id: UUID | None,
    p_principal_id: UUID | None,
    p_kind: str | None,
    p_item: str | None,
) -> Any:
    """functions/catalog_item_granted.sql."""
    return await call_function(
        pool, scope, "catalog_item_granted", (p_tenant_id, p_principal_id, p_kind, p_item)
    )


async def claim_hint(
    pool: LoginPool, scope: Scope, p_run_id: UUID | None, p_address: str | None
) -> Any:
    """functions/claim_hint.sql."""
    return await call_function(pool, scope, "claim_hint", (p_run_id, p_address))


async def claim_provider_session(
    pool: LoginPool,
    scope: Scope,
    p_thread_id: str | None,
    p_driver_drive: int | None,
    p_driver_attempt: int | None,
) -> Any:
    """functions/claim_provider_session.sql."""
    return await call_function(
        pool, scope, "claim_provider_session", (p_thread_id, p_driver_drive, p_driver_attempt)
    )


async def clear_hint(
    pool: LoginPool, scope: Scope, p_run_id: UUID | None, p_scope: str | None
) -> Any:
    """functions/clear_hint.sql."""
    return await call_function(pool, scope, "clear_hint", (p_run_id, p_scope))


async def contract_version(pool: LoginPool) -> Any:
    """functions/contract_version.sql, installation-scoped."""
    return await call_installation_function(pool, "contract_version", ())


async def copy_provider_thread(
    pool: LoginPool,
    scope: Scope,
    p_from_thread_id: str | None,
    p_to_thread_id: str | None,
    p_upto_checkpoint_id: str | None,
    p_unit_address: str | None,
    p_attempt: int | None,
    p_session: int | None,
) -> Any:
    """functions/copy_provider_thread.sql."""
    return await call_function(
        pool,
        scope,
        "copy_provider_thread",
        (
            p_from_thread_id,
            p_to_thread_id,
            p_upto_checkpoint_id,
            p_unit_address,
            p_attempt,
            p_session,
        ),
    )


async def create_tenant(
    pool: LoginPool, p_id: UUID | None, p_application: str | None, p_slug: str | None
) -> Any:
    """functions/create_tenant.sql, installation-scoped."""
    return await call_installation_function(pool, "create_tenant", (p_id, p_application, p_slug))


async def current_tenant(pool: LoginPool, scope: Scope) -> Any:
    """functions/current_tenant.sql."""
    return await call_function(pool, scope, "current_tenant", ())


async def delete_provider_thread(pool: LoginPool, scope: Scope, p_thread_id: str | None) -> Any:
    """functions/delete_provider_thread.sql."""
    return await call_function(pool, scope, "delete_provider_thread", (p_thread_id,))


async def find_principal(pool: LoginPool, p_issuer: str | None, p_subject: str | None) -> Any:
    """functions/find_principal.sql, installation-scoped."""
    return await call_installation_function(pool, "find_principal", (p_issuer, p_subject))


async def index_catalog_projection(
    pool: LoginPool,
    scope: Scope,
    p_tenant_id: UUID | None,
    p_principal_id: UUID | None,
    p_ref: str | None,
    p_hash: str | None,
    p_definitions_hash: str | None,
    p_entries: JsonValue | None,
) -> Any:
    """functions/index_catalog_projection.sql."""
    return await call_function(
        pool,
        scope,
        "index_catalog_projection",
        (p_tenant_id, p_principal_id, p_ref, p_hash, p_definitions_hash, p_entries),
    )


async def load_state(
    pool: LoginPool, scope: Scope, p_run_id: UUID | None, p_scope: str | None
) -> Any:
    """functions/load_state.sql."""
    return await call_function(pool, scope, "load_state", (p_run_id, p_scope))


async def mark_blob_lost(pool: LoginPool, scope: Scope, p_hash: str | None) -> Any:
    """functions/mark_blob_lost.sql."""
    return await call_function(pool, scope, "mark_blob_lost", (p_hash,))


async def navigate_catalog(
    pool: LoginPool,
    scope: Scope,
    p_tenant_id: UUID | None,
    p_principal_id: UUID | None,
    p_request: JsonValue | None,
) -> Any:
    """functions/navigate_catalog.sql."""
    return await call_function(
        pool, scope, "navigate_catalog", (p_tenant_id, p_principal_id, p_request)
    )


async def put_catalog_item(
    pool: LoginPool,
    scope: Scope,
    p_tenant_id: UUID | None,
    p_ref: str | None,
    p_hash: str | None,
    p_document: str | None,
    p_admitted: bool | None,
    p_runnable: bool | None,
    p_tool_definitions: JsonValue | None,
    p_definitions_hash: str | None,
    p_audit_id: UUID | None,
    p_subject_id: UUID | None,
    p_actor_chain: JsonValue | None,
    p_authority: JsonValue | None,
    p_request_id: str | None,
    p_replace: bool | None,
) -> Any:
    """functions/put_catalog_item.sql."""
    return await call_function(
        pool,
        scope,
        "put_catalog_item",
        (
            p_tenant_id,
            p_ref,
            p_hash,
            p_document,
            p_admitted,
            p_runnable,
            p_tool_definitions,
            p_definitions_hash,
            p_audit_id,
            p_subject_id,
            p_actor_chain,
            p_authority,
            p_request_id,
            p_replace,
        ),
    )


async def put_principal(
    pool: LoginPool,
    p_id: UUID | None,
    p_tenant: UUID | None,
    p_kind: str | None,
    p_issuer: str | None,
    p_subject: str | None,
    p_expires_at: datetime | None,
) -> Any:
    """functions/put_principal.sql, installation-scoped."""
    return await call_installation_function(
        pool, "put_principal", (p_id, p_tenant, p_kind, p_issuer, p_subject, p_expires_at)
    )


async def put_provider_checkpoint(
    pool: LoginPool,
    scope: Scope,
    p_thread_id: str | None,
    p_checkpoint_ns: str | None,
    p_checkpoint_id: str | None,
    p_parent_checkpoint_id: str | None,
    p_run_id: UUID | None,
    p_unit_address: str | None,
    p_attempt: int | None,
    p_session: int | None,
    p_body: bytes | None,
    p_body_hash: str | None,
    p_body_type: str | None,
    p_metadata: JsonValue | None,
    p_driver_drive: int | None,
    p_driver_attempt: int | None,
) -> Any:
    """functions/put_provider_checkpoint.sql."""
    return await call_function(
        pool,
        scope,
        "put_provider_checkpoint",
        (
            p_thread_id,
            p_checkpoint_ns,
            p_checkpoint_id,
            p_parent_checkpoint_id,
            p_run_id,
            p_unit_address,
            p_attempt,
            p_session,
            p_body,
            p_body_hash,
            p_body_type,
            p_metadata,
            p_driver_drive,
            p_driver_attempt,
        ),
    )


async def put_provider_checkpoint_writes(
    pool: LoginPool,
    scope: Scope,
    p_thread_id: str | None,
    p_checkpoint_ns: str | None,
    p_checkpoint_id: str | None,
    p_task_id: str | None,
    p_task_path: str | None,
    p_writes: JsonValue | None,
    p_driver_drive: int | None,
    p_driver_attempt: int | None,
) -> Any:
    """functions/put_provider_checkpoint_writes.sql."""
    return await call_function(
        pool,
        scope,
        "put_provider_checkpoint_writes",
        (
            p_thread_id,
            p_checkpoint_ns,
            p_checkpoint_id,
            p_task_id,
            p_task_path,
            p_writes,
            p_driver_drive,
            p_driver_attempt,
        ),
    )


async def put_scoped_principal(
    pool: LoginPool,
    p_id: UUID | None,
    p_tenant: UUID | None,
    p_kind: str | None,
    p_issuer: str | None,
    p_subject: str | None,
    p_operations: list[str] | None,
    p_items: list[str] | None,
) -> Any:
    """functions/put_scoped_principal.sql, installation-scoped."""
    return await call_installation_function(
        pool,
        "put_scoped_principal",
        (p_id, p_tenant, p_kind, p_issuer, p_subject, p_operations, p_items),
    )


async def read_capacity(pool: LoginPool) -> Any:
    """functions/read_capacity.sql, installation-scoped."""
    return await call_installation_function(pool, "read_capacity", ())


async def read_catalog_items(
    pool: LoginPool,
    scope: Scope,
    p_tenant_id: UUID | None,
    p_owner_id: UUID | None,
    p_refs: list[str] | None,
) -> Any:
    """functions/read_catalog_items.sql."""
    return await call_function(pool, scope, "read_catalog_items", (p_tenant_id, p_owner_id, p_refs))


async def record_alive(
    pool: LoginPool,
    scope: Scope,
    p_run_id: UUID | None,
    p_address: str | None,
    p_attempt: int | None,
) -> Any:
    """functions/record_alive.sql."""
    return await call_function(pool, scope, "record_alive", (p_run_id, p_address, p_attempt))


async def record_approval(
    pool: LoginPool,
    scope: Scope,
    p_approval_id: UUID | None,
    p_answer: str | None,
    p_configuration_hash: str | None,
    p_plan_hash: str | None,
    p_renderer_version: int | None,
    p_lapses_at: datetime | None,
    p_audit_id: UUID | None,
    p_subject_id: UUID | None,
    p_actor_chain: JsonValue | None,
    p_authority: JsonValue | None,
    p_request_id: str | None,
) -> Any:
    """functions/record_approval.sql."""
    return await call_function(
        pool,
        scope,
        "record_approval",
        (
            p_approval_id,
            p_answer,
            p_configuration_hash,
            p_plan_hash,
            p_renderer_version,
            p_lapses_at,
            p_audit_id,
            p_subject_id,
            p_actor_chain,
            p_authority,
            p_request_id,
        ),
    )


async def record_blob(
    pool: LoginPool,
    scope: Scope,
    p_hash: str | None,
    p_size: int | None,
    p_media_type: str | None,
    p_data_class: str | None,
    p_outside: bool | None,
) -> Any:
    """functions/record_blob.sql."""
    return await call_function(
        pool, scope, "record_blob", (p_hash, p_size, p_media_type, p_data_class, p_outside)
    )


async def record_check(
    pool: LoginPool,
    scope: Scope,
    p_tenant_id: UUID | None,
    p_workflow_id: UUID | None,
    p_manifest_hash: str | None,
    p_result_hash: str | None,
    p_release: str | None,
    p_catalog_generation: str | None,
    p_provider_table_version: str | None,
    p_outcome: str | None,
    p_refusals: JsonValue | None,
    p_open_items: JsonValue | None,
    p_warnings: JsonValue | None,
    p_forecast_hash: str | None,
    p_lock_hash: str | None,
    p_lock_entries: JsonValue | None,
    p_subject_id: UUID | None,
    p_actor_chain: JsonValue | None,
    p_authority: JsonValue | None,
) -> Any:
    """functions/record_check.sql."""
    return await call_function(
        pool,
        scope,
        "record_check",
        (
            p_tenant_id,
            p_workflow_id,
            p_manifest_hash,
            p_result_hash,
            p_release,
            p_catalog_generation,
            p_provider_table_version,
            p_outcome,
            p_refusals,
            p_open_items,
            p_warnings,
            p_forecast_hash,
            p_lock_hash,
            p_lock_entries,
            p_subject_id,
            p_actor_chain,
            p_authority,
        ),
    )


async def record_session_started(
    pool: LoginPool,
    scope: Scope,
    p_run_id: UUID | None,
    p_address: str | None,
    p_attempt: int | None,
    p_session: int | None,
    p_configuration_hash: str | None,
    p_instruction_hash: str | None,
    p_tools_hash: str | None,
    p_placements: JsonValue | None,
) -> Any:
    """functions/record_session_started.sql."""
    return await call_function(
        pool,
        scope,
        "record_session_started",
        (
            p_run_id,
            p_address,
            p_attempt,
            p_session,
            p_configuration_hash,
            p_instruction_hash,
            p_tools_hash,
            p_placements,
        ),
    )


async def record_unit_condition(
    pool: LoginPool,
    scope: Scope,
    p_run_id: UUID | None,
    p_address: str | None,
    p_attempt: int | None,
    p_session: int | None,
    p_wait_id: str | None,
    p_condition: str | None,
) -> Any:
    """functions/record_unit_condition.sql."""
    return await call_function(
        pool,
        scope,
        "record_unit_condition",
        (p_run_id, p_address, p_attempt, p_session, p_wait_id, p_condition),
    )


async def report_capacity(
    pool: LoginPool,
    p_process: str | None,
    p_queue_class: str | None,
    p_slots: int | None,
    p_free: int | None,
) -> Any:
    """functions/report_capacity.sql, installation-scoped."""
    return await call_installation_function(
        pool, "report_capacity", (p_process, p_queue_class, p_slots, p_free)
    )


async def resolve_latest_of(
    pool: LoginPool, scope: Scope, p_tenant_id: UUID | None, p_kind: str | None, p_item: str | None
) -> Any:
    """functions/resolve_latest_of.sql."""
    return await call_function(pool, scope, "resolve_latest_of", (p_tenant_id, p_kind, p_item))


async def revoke_approval(
    pool: LoginPool,
    scope: Scope,
    p_approval_id: UUID | None,
    p_reason: str | None,
    p_audit_id: UUID | None,
    p_subject_id: UUID | None,
    p_actor_chain: JsonValue | None,
    p_authority: JsonValue | None,
    p_request_id: str | None,
) -> Any:
    """functions/revoke_approval.sql."""
    return await call_function(
        pool,
        scope,
        "revoke_approval",
        (
            p_approval_id,
            p_reason,
            p_audit_id,
            p_subject_id,
            p_actor_chain,
            p_authority,
            p_request_id,
        ),
    )


async def revoke_principal(
    pool: LoginPool,
    scope: Scope,
    p_principal_id: UUID | None,
    p_audit_id: UUID | None,
    p_subject_id: UUID | None,
    p_actor_chain: JsonValue | None,
    p_authority: JsonValue | None,
    p_request_id: str | None,
) -> Any:
    """functions/revoke_principal.sql."""
    return await call_function(
        pool,
        scope,
        "revoke_principal",
        (p_principal_id, p_audit_id, p_subject_id, p_actor_chain, p_authority, p_request_id),
    )


async def seal_configuration(
    pool: LoginPool,
    scope: Scope,
    p_run_id: UUID | None,
    p_approval_id: UUID | None,
    p_short_code: str | None,
    p_workflow_id: UUID | None,
    p_owner: UUID | None,
    p_version: str | None,
    p_hash: str | None,
    p_stable_hash: str | None,
    p_per_run_hash: str | None,
    p_document_hash: str | None,
    p_plan_hash: str | None,
    p_renderer_version: int | None,
    p_manifest_hash: str | None,
    p_lock_hash: str | None,
    p_check_result_id: UUID | None,
    p_graph_hash: str | None,
    p_compile_product_hash: str | None,
    p_forecast_hash: str | None,
    p_scheduler: str | None,
    p_scope_width: int | None,
    p_silence_bound_s: int | None,
    p_reconcile_interval_s: int | None,
    p_admission_batch: int | None,
    p_fairness: str | None,
    p_blobs: list[str] | None,
    p_parent_run_id: UUID | None,
    p_root_run_id: UUID | None,
    p_graph: str | None,
    p_stage_configurations: JsonValue | None,
    p_inputs: JsonValue | None,
    p_lapses_at: datetime | None,
    p_audit_id: UUID | None,
    p_subject_id: UUID | None,
    p_actor_chain: JsonValue | None,
    p_authority: JsonValue | None,
    p_request_id: str | None,
    p_audit_inputs: JsonValue | None,
) -> Any:
    """functions/seal_configuration.sql."""
    return await call_function(
        pool,
        scope,
        "seal_configuration",
        (
            p_run_id,
            p_approval_id,
            p_short_code,
            p_workflow_id,
            p_owner,
            p_version,
            p_hash,
            p_stable_hash,
            p_per_run_hash,
            p_document_hash,
            p_plan_hash,
            p_renderer_version,
            p_manifest_hash,
            p_lock_hash,
            p_check_result_id,
            p_graph_hash,
            p_compile_product_hash,
            p_forecast_hash,
            p_scheduler,
            p_scope_width,
            p_silence_bound_s,
            p_reconcile_interval_s,
            p_admission_batch,
            p_fairness,
            p_blobs,
            p_parent_run_id,
            p_root_run_id,
            p_graph,
            p_stage_configurations,
            p_inputs,
            p_lapses_at,
            p_audit_id,
            p_subject_id,
            p_actor_chain,
            p_authority,
            p_request_id,
            p_audit_inputs,
        ),
    )


async def set_catalog_item_state(
    pool: LoginPool,
    scope: Scope,
    p_tenant_id: UUID | None,
    p_ref: str | None,
    p_state: str | None,
    p_audit_id: UUID | None,
    p_subject_id: UUID | None,
    p_actor_chain: JsonValue | None,
    p_authority: JsonValue | None,
    p_request_id: str | None,
) -> Any:
    """functions/set_catalog_item_state.sql."""
    return await call_function(
        pool,
        scope,
        "set_catalog_item_state",
        (
            p_tenant_id,
            p_ref,
            p_state,
            p_audit_id,
            p_subject_id,
            p_actor_chain,
            p_authority,
            p_request_id,
        ),
    )


async def settle_unit_attempt(
    pool: LoginPool,
    scope: Scope,
    p_run_id: UUID | None,
    p_address: str | None,
    p_attempt: int | None,
    p_settlement: str | None,
    p_saved_result: JsonValue | None,
    p_result_hash: str | None,
) -> Any:
    """functions/settle_unit_attempt.sql."""
    return await call_function(
        pool,
        scope,
        "settle_unit_attempt",
        (p_run_id, p_address, p_attempt, p_settlement, p_saved_result, p_result_hash),
    )


async def start_run(
    pool: LoginPool,
    scope: Scope,
    p_run_id: UUID | None,
    p_decision_id: UUID | None,
    p_audit_id: UUID | None,
    p_subject_id: UUID | None,
    p_actor_chain: JsonValue | None,
    p_authority: JsonValue | None,
    p_request_id: str | None,
) -> Any:
    """functions/start_run.sql."""
    return await call_function(
        pool,
        scope,
        "start_run",
        (
            p_run_id,
            p_decision_id,
            p_audit_id,
            p_subject_id,
            p_actor_chain,
            p_authority,
            p_request_id,
        ),
    )


async def tenant_application(pool: LoginPool, p_tenant_id: UUID | None) -> Any:
    """functions/tenant_application.sql, installation-scoped."""
    return await call_installation_function(pool, "tenant_application", (p_tenant_id,))
