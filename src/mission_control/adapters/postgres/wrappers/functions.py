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


async def accept_command(
    pool: LoginPool,
    scope: Scope,
    p_run_id: UUID | None,
    p_address: str | None,
    p_attempt: int | None,
    p_generation: int | None,
    p_actor: UUID | None,
    p_operation: str | None,
    p_request: str | None,
    p_kind: str | None,
    p_payload: JsonValue | None,
    p_digest: str | None,
) -> Any:
    """functions/accept_command.sql."""
    return await call_function(
        pool,
        scope,
        "accept_command",
        (
            p_run_id,
            p_address,
            p_attempt,
            p_generation,
            p_actor,
            p_operation,
            p_request,
            p_kind,
            p_payload,
            p_digest,
        ),
    )


async def admit_catalog_item(
    pool: LoginPool,
    scope: Scope,
    p_tenant_id: UUID | None,
    p_ref: str | None,
    p_operation: str | None,
    p_audit_id: UUID | None,
    p_subject_id: UUID | None,
    p_actor_chain: JsonValue | None,
    p_authority: JsonValue | None,
    p_request_id: str | None,
) -> Any:
    """functions/admit_catalog_item.sql."""
    return await call_function(
        pool,
        scope,
        "admit_catalog_item",
        (
            p_tenant_id,
            p_ref,
            p_operation,
            p_audit_id,
            p_subject_id,
            p_actor_chain,
            p_authority,
            p_request_id,
        ),
    )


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


async def append_exit_events(
    pool: LoginPool, scope: Scope, p_tenant_id: UUID | None, p_events: JsonValue | None
) -> Any:
    """functions/append_exit_events.sql."""
    return await call_function(pool, scope, "append_exit_events", (p_tenant_id, p_events))


async def apply_child_invocation(
    pool: LoginPool,
    scope: Scope,
    p_run_id: UUID | None,
    p_parent: str | None,
    p_attempt: int | None,
    p_session: int | None,
    p_actor: str | None,
    p_call: str | None,
    p_digest: str | None,
    p_verb: str | None,
    p_name: str | None,
    p_fields: JsonValue | None,
) -> Any:
    """functions/apply_child_invocation.sql."""
    return await call_function(
        pool,
        scope,
        "apply_child_invocation",
        (
            p_run_id,
            p_parent,
            p_attempt,
            p_session,
            p_actor,
            p_call,
            p_digest,
            p_verb,
            p_name,
            p_fields,
        ),
    )


async def apply_control_command(
    pool: LoginPool,
    scope: Scope,
    p_run_id: UUID | None,
    p_address: str | None,
    p_attempt: int | None,
    p_generation: int | None,
    p_actor: UUID | None,
    p_operation: str | None,
    p_request: str | None,
    p_kind: str | None,
    p_payload: JsonValue | None,
    p_digest: str | None,
) -> Any:
    """functions/apply_control_command.sql."""
    return await call_function(
        pool,
        scope,
        "apply_control_command",
        (
            p_run_id,
            p_address,
            p_attempt,
            p_generation,
            p_actor,
            p_operation,
            p_request,
            p_kind,
            p_payload,
            p_digest,
        ),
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


async def apply_request_answer(
    pool: LoginPool,
    scope: Scope,
    p_request_ref: UUID | None,
    p_version: int | None,
    p_actor: UUID | None,
    p_choice: str | None,
) -> Any:
    """functions/apply_request_answer.sql."""
    return await call_function(
        pool, scope, "apply_request_answer", (p_request_ref, p_version, p_actor, p_choice)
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
    p_operation: str | None,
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
            p_operation,
            p_audit_id,
            p_subject_id,
            p_actor_chain,
            p_authority,
            p_request_id,
        ),
    )


async def archive_secret(
    pool: LoginPool,
    scope: Scope,
    p_tenant_id: UUID | None,
    p_name: str | None,
    p_operation: str | None,
    p_audit_id: UUID | None,
    p_subject_id: UUID | None,
    p_actor_chain: JsonValue | None,
    p_authority: JsonValue | None,
    p_request_id: str | None,
) -> Any:
    """functions/archive_secret.sql."""
    return await call_function(
        pool,
        scope,
        "archive_secret",
        (
            p_tenant_id,
            p_name,
            p_operation,
            p_audit_id,
            p_subject_id,
            p_actor_chain,
            p_authority,
            p_request_id,
        ),
    )


async def cancel_covered_call(
    pool: LoginPool,
    scope: Scope,
    p_run_id: UUID | None,
    p_address: str | None,
    p_attempt: int | None,
) -> Any:
    """functions/cancel_covered_call.sql."""
    return await call_function(pool, scope, "cancel_covered_call", (p_run_id, p_address, p_attempt))


async def catalog_describe(
    pool: LoginPool,
    scope: Scope,
    p_tenant_id: UUID | None,
    p_principal_id: UUID | None,
    p_request: JsonValue | None,
) -> Any:
    """functions/catalog_describe.sql."""
    return await call_function(
        pool, scope, "catalog_describe", (p_tenant_id, p_principal_id, p_request)
    )


async def catalog_find(
    pool: LoginPool,
    scope: Scope,
    p_tenant_id: UUID | None,
    p_principal_id: UUID | None,
    p_request: JsonValue | None,
) -> Any:
    """functions/catalog_find.sql."""
    return await call_function(
        pool, scope, "catalog_find", (p_tenant_id, p_principal_id, p_request)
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


async def catalog_orient(
    pool: LoginPool,
    scope: Scope,
    p_tenant_id: UUID | None,
    p_principal_id: UUID | None,
    p_request: JsonValue | None,
) -> Any:
    """functions/catalog_orient.sql."""
    return await call_function(
        pool, scope, "catalog_orient", (p_tenant_id, p_principal_id, p_request)
    )


async def change_workflow_right(
    pool: LoginPool,
    scope: Scope,
    p_workflow_id: UUID | None,
    p_actor: UUID | None,
    p_person: UUID | None,
    p_right: str | None,
    p_enable: bool | None,
) -> Any:
    """functions/change_workflow_right.sql."""
    return await call_function(
        pool, scope, "change_workflow_right", (p_workflow_id, p_actor, p_person, p_right, p_enable)
    )


async def choose_fork_line(
    pool: LoginPool,
    scope: Scope,
    p_group: UUID | None,
    p_run: UUID | None,
    p_generation: int | None,
    p_actor: UUID | None,
    p_operation: str | None,
    p_act: UUID | None,
    p_key: UUID | None,
) -> Any:
    """functions/choose_fork_line.sql."""
    return await call_function(
        pool,
        scope,
        "choose_fork_line",
        (p_group, p_run, p_generation, p_actor, p_operation, p_act, p_key),
    )


async def claim_commands(
    pool: LoginPool,
    scope: Scope,
    p_run_id: UUID | None,
    p_address: str | None,
    p_attempt: int | None,
    p_generation: int | None,
    p_claimant: UUID | None,
    p_drive: int | None,
    p_retry: int | None,
    p_known: list[str] | None,
) -> Any:
    """functions/claim_commands.sql."""
    return await call_function(
        pool,
        scope,
        "claim_commands",
        (p_run_id, p_address, p_attempt, p_generation, p_claimant, p_drive, p_retry, p_known),
    )


async def claim_export_delivery(
    pool: LoginPool, scope: Scope, p_target: str | None, p_pin: str | None, p_claim: UUID | None
) -> Any:
    """functions/claim_export_delivery.sql."""
    return await call_function(pool, scope, "claim_export_delivery", (p_target, p_pin, p_claim))


async def claim_hint(
    pool: LoginPool, scope: Scope, p_run_id: UUID | None, p_address: str | None
) -> Any:
    """functions/claim_hint.sql."""
    return await call_function(pool, scope, "claim_hint", (p_run_id, p_address))


async def claim_operator_result(
    pool: LoginPool,
    scope: Scope,
    p_run_id: UUID | None,
    p_address: str | None,
    p_attempt: int | None,
    p_key: str | None,
    p_pin: str | None,
    p_inputs: JsonValue | None,
    p_params_hash: str | None,
    p_holder: UUID | None,
    p_script: bool | None,
) -> Any:
    """functions/claim_operator_result.sql."""
    return await call_function(
        pool,
        scope,
        "claim_operator_result",
        (p_run_id, p_address, p_attempt, p_key, p_pin, p_inputs, p_params_hash, p_holder, p_script),
    )


async def claim_output_candidate(
    pool: LoginPool, scope: Scope, p_target: str | None, p_claim_id: UUID | None
) -> Any:
    """functions/claim_output_candidate.sql."""
    return await call_function(pool, scope, "claim_output_candidate", (p_target, p_claim_id))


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


async def claim_sandbox(
    pool: LoginPool,
    scope: Scope,
    p_tenant_id: UUID | None,
    p_id: str | None,
    p_provider: str | None,
    p_run_id: UUID | None,
    p_unit_address: str | None,
    p_attempt: int | None,
    p_recipe_hash: str | None,
    p_size: str | None,
    p_network: str | None,
    p_hosts: list[str] | None,
    p_grants: JsonValue | None,
) -> Any:
    """functions/claim_sandbox.sql."""
    return await call_function(
        pool,
        scope,
        "claim_sandbox",
        (
            p_tenant_id,
            p_id,
            p_provider,
            p_run_id,
            p_unit_address,
            p_attempt,
            p_recipe_hash,
            p_size,
            p_network,
            p_hosts,
            p_grants,
        ),
    )


async def clear_hint(
    pool: LoginPool, scope: Scope, p_run_id: UUID | None, p_scope: str | None
) -> Any:
    """functions/clear_hint.sql."""
    return await call_function(pool, scope, "clear_hint", (p_run_id, p_scope))


async def compare_fork_judge(
    pool: LoginPool,
    scope: Scope,
    p_left: UUID | None,
    p_right: UUID | None,
    p_snapshot: UUID | None,
    p_actor: UUID | None,
    p_judge: UUID | None,
    p_left_output: UUID | None,
    p_right_output: UUID | None,
) -> Any:
    """functions/compare_fork_judge.sql."""
    return await call_function(
        pool,
        scope,
        "compare_fork_judge",
        (p_left, p_right, p_snapshot, p_actor, p_judge, p_left_output, p_right_output),
    )


async def compare_fork_lines(
    pool: LoginPool,
    scope: Scope,
    p_left: UUID | None,
    p_right: UUID | None,
    p_snapshot: UUID | None,
    p_actor: UUID | None,
) -> Any:
    """functions/compare_fork_lines.sql."""
    return await call_function(
        pool, scope, "compare_fork_lines", (p_left, p_right, p_snapshot, p_actor)
    )


async def configure_money_policy(
    pool: LoginPool,
    scope: Scope,
    p_actor: UUID | None,
    p_expected: int | None,
    p_maximum: str | None,
    p_price_ref: str | None,
    p_rate: str | None,
) -> Any:
    """functions/configure_money_policy.sql."""
    return await call_function(
        pool, scope, "configure_money_policy", (p_actor, p_expected, p_maximum, p_price_ref, p_rate)
    )


async def confirm_output_edit(
    pool: LoginPool,
    scope: Scope,
    p_request: UUID | None,
    p_actor: UUID | None,
    p_parent: UUID | None,
    p_hash: str | None,
    p_size: int | None,
    p_contract: str | None,
) -> Any:
    """functions/confirm_output_edit.sql."""
    return await call_function(
        pool,
        scope,
        "confirm_output_edit",
        (p_request, p_actor, p_parent, p_hash, p_size, p_contract),
    )


async def confirm_person_passkey(
    pool: LoginPool,
    scope: Scope,
    p_key: UUID | None,
    p_person: UUID | None,
    p_challenge: str | None,
    p_purpose: str | None,
    p_count: int | None,
    p_success: bool | None,
    p_act: UUID | None,
) -> Any:
    """functions/confirm_person_passkey.sql."""
    return await call_function(
        pool,
        scope,
        "confirm_person_passkey",
        (p_key, p_person, p_challenge, p_purpose, p_count, p_success, p_act),
    )


async def contract_version(pool: LoginPool) -> Any:
    """functions/contract_version.sql, installation-scoped."""
    return await call_installation_function(pool, "contract_version", ())


async def copy_provider_point(
    pool: LoginPool,
    scope: Scope,
    p_run_id: UUID | None,
    p_unit_address: str | None,
    p_attempt: int | None,
    p_source_session: int | None,
    p_source_thread: str | None,
    p_namespace: str | None,
    p_checkpoint: str | None,
    p_destination_session: int | None,
    p_destination_thread: str | None,
) -> Any:
    """functions/copy_provider_point.sql."""
    return await call_function(
        pool,
        scope,
        "copy_provider_point",
        (
            p_run_id,
            p_unit_address,
            p_attempt,
            p_source_session,
            p_source_thread,
            p_namespace,
            p_checkpoint,
            p_destination_session,
            p_destination_thread,
        ),
    )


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


async def effect_intent(
    pool: LoginPool,
    scope: Scope,
    p_run: UUID | None,
    p_address: str | None,
    p_attempt: int | None,
    p_target: str | None,
    p_digest: str | None,
    p_plan: str | None,
    p_key: UUID | None,
    p_confirm: JsonValue | None,
) -> Any:
    """functions/effect_intent.sql."""
    return await call_function(
        pool,
        scope,
        "effect_intent",
        (p_run, p_address, p_attempt, p_target, p_digest, p_plan, p_key, p_confirm),
    )


async def enable_agent_subscription(
    pool: LoginPool,
    p_tenant: UUID | None,
    p_sponsor: UUID | None,
    p_agent: UUID | None,
    p_before: list[str] | None,
) -> Any:
    """functions/enable_agent_subscription.sql, installation-scoped."""
    return await call_installation_function(
        pool, "enable_agent_subscription", (p_tenant, p_sponsor, p_agent, p_before)
    )


async def enrol_person_passkey(
    pool: LoginPool,
    scope: Scope,
    p_person: UUID | None,
    p_token_hash: str | None,
    p_credential: str | None,
    p_public_key: str | None,
    p_counter: int | None,
) -> Any:
    """functions/enrol_person_passkey.sql."""
    return await call_function(
        pool,
        scope,
        "enrol_person_passkey",
        (p_person, p_token_hash, p_credential, p_public_key, p_counter),
    )


async def extend_agent_catalog(
    pool: LoginPool,
    p_tenant: UUID | None,
    p_sponsor: UUID | None,
    p_agent: UUID | None,
    p_before: list[str] | None,
    p_after: list[str] | None,
) -> Any:
    """functions/extend_agent_catalog.sql, installation-scoped."""
    return await call_installation_function(
        pool, "extend_agent_catalog", (p_tenant, p_sponsor, p_agent, p_before, p_after)
    )


async def extend_container_limit(
    pool: LoginPool,
    scope: Scope,
    p_run_id: UUID | None,
    p_address: str | None,
    p_position: int | None,
    p_limit: int | None,
    p_actor: UUID | None,
) -> Any:
    """functions/extend_container_limit.sql."""
    return await call_function(
        pool, scope, "extend_container_limit", (p_run_id, p_address, p_position, p_limit, p_actor)
    )


async def fence_export_delivery(
    pool: LoginPool, scope: Scope, p_key: UUID | None, p_claim: UUID | None
) -> Any:
    """functions/fence_export_delivery.sql."""
    return await call_function(pool, scope, "fence_export_delivery", (p_key, p_claim))


async def find_ceremony_person(pool: LoginPool, p_kind: str | None, p_value: str | None) -> Any:
    """functions/find_ceremony_person.sql, installation-scoped."""
    return await call_installation_function(pool, "find_ceremony_person", (p_kind, p_value))


async def find_principal(pool: LoginPool, p_issuer: str | None, p_subject: str | None) -> Any:
    """functions/find_principal.sql, installation-scoped."""
    return await call_installation_function(pool, "find_principal", (p_issuer, p_subject))


async def finish_export_delivery(
    pool: LoginPool,
    scope: Scope,
    p_key: UUID | None,
    p_claim: UUID | None,
    p_state: str | None,
    p_receipt: JsonValue | None,
) -> Any:
    """functions/finish_export_delivery.sql."""
    return await call_function(
        pool, scope, "finish_export_delivery", (p_key, p_claim, p_state, p_receipt)
    )


async def finish_operator_result(
    pool: LoginPool,
    scope: Scope,
    p_run_id: UUID | None,
    p_address: str | None,
    p_attempt: int | None,
    p_key: str | None,
    p_holder: UUID | None,
    p_hash: str | None,
    p_failure: JsonValue | None,
) -> Any:
    """functions/finish_operator_result.sql."""
    return await call_function(
        pool,
        scope,
        "finish_operator_result",
        (p_run_id, p_address, p_attempt, p_key, p_holder, p_hash, p_failure),
    )


async def fork_group_start(
    pool: LoginPool,
    scope: Scope,
    p_ref: UUID | None,
    p_hash: str | None,
    p_actor: UUID | None,
    p_operation: str | None,
    p_start_operation: str | None,
    p_act: UUID | None,
    p_key: UUID | None,
    p_signed: JsonValue | None,
    p_plan_text: str | None,
    p_launches: JsonValue | None,
    p_chain: JsonValue | None,
    p_authority: JsonValue | None,
) -> Any:
    """functions/fork_group_start.sql."""
    return await call_function(
        pool,
        scope,
        "fork_group_start",
        (
            p_ref,
            p_hash,
            p_actor,
            p_operation,
            p_start_operation,
            p_act,
            p_key,
            p_signed,
            p_plan_text,
            p_launches,
            p_chain,
            p_authority,
        ),
    )


async def index_catalog_search(
    pool: LoginPool,
    scope: Scope,
    p_tenant_id: UUID | None,
    p_principal_id: UUID | None,
    p_ref: str | None,
    p_hash: str | None,
    p_definitions_hash: str | None,
    p_docs: JsonValue | None,
) -> Any:
    """functions/index_catalog_search.sql."""
    return await call_function(
        pool,
        scope,
        "index_catalog_search",
        (p_tenant_id, p_principal_id, p_ref, p_hash, p_definitions_hash, p_docs),
    )


async def inspect_output_edit(
    pool: LoginPool,
    scope: Scope,
    p_request: UUID | None,
    p_actor: UUID | None,
    p_parent: UUID | None,
    p_hash: str | None,
) -> Any:
    """functions/inspect_output_edit.sql."""
    return await call_function(
        pool, scope, "inspect_output_edit", (p_request, p_actor, p_parent, p_hash)
    )


async def issue_person_enrolment(
    pool: LoginPool,
    p_tenant: UUID | None,
    p_person: UUID | None,
    p_issuer: str | None,
    p_name: str | None,
    p_operations: list[str] | None,
    p_items: list[str] | None,
    p_hash: str | None,
) -> Any:
    """functions/issue_person_enrolment.sql, installation-scoped."""
    return await call_installation_function(
        pool,
        "issue_person_enrolment",
        (p_tenant, p_person, p_issuer, p_name, p_operations, p_items, p_hash),
    )


async def load_state(
    pool: LoginPool, scope: Scope, p_run_id: UUID | None, p_scope: str | None
) -> Any:
    """functions/load_state.sql."""
    return await call_function(pool, scope, "load_state", (p_run_id, p_scope))


async def mark_blob_lost(pool: LoginPool, scope: Scope, p_hash: str | None) -> Any:
    """functions/mark_blob_lost.sql."""
    return await call_function(pool, scope, "mark_blob_lost", (p_hash,))


async def mark_command_applied(
    pool: LoginPool,
    scope: Scope,
    p_run_id: UUID | None,
    p_address: str | None,
    p_attempt: int | None,
    p_generation: int | None,
    p_received: int | None,
    p_claimant: UUID | None,
    p_boundary: str | None,
) -> Any:
    """functions/mark_command_applied.sql."""
    return await call_function(
        pool,
        scope,
        "mark_command_applied",
        (p_run_id, p_address, p_attempt, p_generation, p_received, p_claimant, p_boundary),
    )


async def park_budget_unit(
    pool: LoginPool,
    scope: Scope,
    p_run_id: UUID | None,
    p_address: str | None,
    p_attempt: int | None,
    p_session: int | None,
    p_wait_id: str | None,
    p_snapshot: str | None,
) -> Any:
    """functions/park_budget_unit.sql."""
    return await call_function(
        pool,
        scope,
        "park_budget_unit",
        (p_run_id, p_address, p_attempt, p_session, p_wait_id, p_snapshot),
    )


async def person_act(
    pool: LoginPool,
    scope: Scope,
    p_mode: str | None,
    p_person: UUID | None,
    p_actor: UUID | None,
    p_id: UUID | None,
    p_request: str | None,
    p_name: str | None,
    p_fields: JsonValue | None,
) -> Any:
    """functions/person_act.sql."""
    return await call_function(
        pool, scope, "person_act", (p_mode, p_person, p_actor, p_id, p_request, p_name, p_fields)
    )


async def pin_session_memory(
    pool: LoginPool,
    scope: Scope,
    p_run_id: UUID | None,
    p_address: str | None,
    p_attempt: int | None,
    p_session: int | None,
) -> Any:
    """functions/pin_session_memory.sql."""
    return await call_function(
        pool, scope, "pin_session_memory", (p_run_id, p_address, p_attempt, p_session)
    )


async def previous_workflow_export(
    pool: LoginPool,
    scope: Scope,
    p_workflow: UUID | None,
    p_owner: UUID | None,
    p_export: str | None,
) -> Any:
    """functions/previous_workflow_export.sql."""
    return await call_function(
        pool, scope, "previous_workflow_export", (p_workflow, p_owner, p_export)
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
    p_operation: str | None,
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
            p_operation,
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


async def put_secret(
    pool: LoginPool,
    scope: Scope,
    p_tenant_id: UUID | None,
    p_name: str | None,
    p_sealed: bytes | None,
    p_key_id: str | None,
    p_hosts: list[str] | None,
    p_operation: str | None,
    p_audit_id: UUID | None,
    p_subject_id: UUID | None,
    p_actor_chain: JsonValue | None,
    p_authority: JsonValue | None,
    p_request_id: str | None,
) -> Any:
    """functions/put_secret.sql."""
    return await call_function(
        pool,
        scope,
        "put_secret",
        (
            p_tenant_id,
            p_name,
            p_sealed,
            p_key_id,
            p_hosts,
            p_operation,
            p_audit_id,
            p_subject_id,
            p_actor_chain,
            p_authority,
            p_request_id,
        ),
    )


async def read_attempt_answers(
    pool: LoginPool,
    scope: Scope,
    p_run_id: UUID | None,
    p_address: str | None,
    p_attempt: int | None,
) -> Any:
    """functions/read_attempt_answers.sql."""
    return await call_function(
        pool, scope, "read_attempt_answers", (p_run_id, p_address, p_attempt)
    )


async def read_candidate_operation(
    pool: LoginPool,
    scope: Scope,
    p_run_id: UUID | None,
    p_address: str | None,
    p_attempt: int | None,
    p_output: str | None,
    p_revision: int | None,
    p_target: str | None,
) -> Any:
    """functions/read_candidate_operation.sql."""
    return await call_function(
        pool,
        scope,
        "read_candidate_operation",
        (p_run_id, p_address, p_attempt, p_output, p_revision, p_target),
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


async def read_child_exchange(
    pool: LoginPool,
    scope: Scope,
    p_run_id: UUID | None,
    p_parent: str | None,
    p_attempt: int | None,
    p_session: int | None,
    p_name: str | None,
    p_exchange: int | None,
) -> Any:
    """functions/read_child_exchange.sql."""
    return await call_function(
        pool,
        scope,
        "read_child_exchange",
        (p_run_id, p_parent, p_attempt, p_session, p_name, p_exchange),
    )


async def read_command(
    pool: LoginPool,
    scope: Scope,
    p_run_id: UUID | None,
    p_actor: UUID | None,
    p_sender: UUID | None,
    p_id: str | None,
) -> Any:
    """functions/read_command.sql."""
    return await call_function(pool, scope, "read_command", (p_run_id, p_actor, p_sender, p_id))


async def read_covered_result(
    pool: LoginPool,
    scope: Scope,
    p_run_id: UUID | None,
    p_address: str | None,
    p_attempt: int | None,
) -> Any:
    """functions/read_covered_result.sql."""
    return await call_function(pool, scope, "read_covered_result", (p_run_id, p_address, p_attempt))


async def read_export_deliveries(pool: LoginPool, scope: Scope, p_run: UUID | None) -> Any:
    """functions/read_export_deliveries.sql."""
    return await call_function(pool, scope, "read_export_deliveries", (p_run,))


async def read_fork_source(
    pool: LoginPool,
    scope: Scope,
    p_run: UUID | None,
    p_actor: UUID | None,
    p_operation: str | None,
    p_unit: str | None,
    p_attempt: int | None,
    p_session: int | None,
    p_entry: str | None,
    p_position: int | None,
) -> Any:
    """functions/read_fork_source.sql."""
    return await call_function(
        pool,
        scope,
        "read_fork_source",
        (p_run, p_actor, p_operation, p_unit, p_attempt, p_session, p_entry, p_position),
    )


async def read_money_account(
    pool: LoginPool,
    scope: Scope,
    p_run_id: UUID | None,
    p_actor: UUID | None,
    p_operation: str | None,
    p_after: int | None,
    p_through: int | None,
) -> Any:
    """functions/read_money_account.sql."""
    return await call_function(
        pool, scope, "read_money_account", (p_run_id, p_actor, p_operation, p_after, p_through)
    )


async def read_output_revision(
    pool: LoginPool,
    scope: Scope,
    p_run_id: UUID | None,
    p_address: str | None,
    p_attempt: int | None,
    p_output: str | None,
    p_revision: int | None,
    p_principal: UUID | None,
) -> Any:
    """functions/read_output_revision.sql."""
    return await call_function(
        pool,
        scope,
        "read_output_revision",
        (p_run_id, p_address, p_attempt, p_output, p_revision, p_principal),
    )


async def read_record_workspace(
    pool: LoginPool, scope: Scope, p_run_id: UUID | None, p_reader: UUID | None
) -> Any:
    """functions/read_record_workspace.sql."""
    return await call_function(pool, scope, "read_record_workspace", (p_run_id, p_reader))


async def read_review_packet(
    pool: LoginPool,
    scope: Scope,
    p_run_id: UUID | None,
    p_address: str | None,
    p_round: int | None,
    p_actor: UUID | None,
) -> Any:
    """functions/read_review_packet.sql."""
    return await call_function(
        pool, scope, "read_review_packet", (p_run_id, p_address, p_round, p_actor)
    )


async def read_run_feed(
    pool: LoginPool,
    scope: Scope,
    p_run_id: UUID | None,
    p_reader: UUID | None,
    p_prefix: str | None,
    p_mark: UUID | None,
    p_limit: int | None,
) -> Any:
    """functions/read_run_feed.sql."""
    return await call_function(
        pool, scope, "read_run_feed", (p_run_id, p_reader, p_prefix, p_mark, p_limit)
    )


async def read_run_subscription(
    pool: LoginPool,
    scope: Scope,
    p_run: UUID | None,
    p_reader: UUID | None,
    p_prefix: str | None,
    p_view: JsonValue | None,
    p_cursor: UUID | None,
    p_through: UUID | None,
    p_history: bool | None,
    p_limit: int | None,
) -> Any:
    """functions/read_run_subscription.sql."""
    return await call_function(
        pool,
        scope,
        "read_run_subscription",
        (p_run, p_reader, p_prefix, p_view, p_cursor, p_through, p_history, p_limit),
    )


async def read_sandbox_exit(pool: LoginPool, p_address: str | None) -> Any:
    """functions/read_sandbox_exit.sql, installation-scoped."""
    return await call_installation_function(pool, "read_sandbox_exit", (p_address,))


async def read_secrets(
    pool: LoginPool, scope: Scope, p_tenant_id: UUID | None, p_names: list[str] | None
) -> Any:
    """functions/read_secrets.sql."""
    return await call_function(pool, scope, "read_secrets", (p_tenant_id, p_names))


async def read_stage_hold(
    pool: LoginPool,
    scope: Scope,
    p_run_id: UUID | None,
    p_address: str | None,
    p_attempt: int | None,
    p_actor: UUID | None,
) -> Any:
    """functions/read_stage_hold.sql."""
    return await call_function(
        pool, scope, "read_stage_hold", (p_run_id, p_address, p_attempt, p_actor)
    )


async def read_workspace_snapshot(
    pool: LoginPool,
    scope: Scope,
    p_run_id: UUID | None,
    p_address: str | None,
    p_attempt: int | None,
) -> Any:
    """functions/read_workspace_snapshot.sql."""
    return await call_function(
        pool, scope, "read_workspace_snapshot", (p_run_id, p_address, p_attempt)
    )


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
    p_operation: str | None,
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
            p_operation,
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


async def record_permitted(
    pool: LoginPool,
    scope: Scope,
    p_run_id: UUID | None,
    p_reader: UUID | None,
    p_prefix: str | None,
) -> Any:
    """functions/record_permitted.sql."""
    return await call_function(pool, scope, "record_permitted", (p_run_id, p_reader, p_prefix))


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


async def register_steering_file(
    pool: LoginPool,
    scope: Scope,
    p_run_id: UUID | None,
    p_address: str | None,
    p_attempt: int | None,
    p_generation: int | None,
    p_actor: UUID | None,
    p_operation: str | None,
    p_ref: str | None,
    p_hash: str | None,
    p_commit: bool | None,
) -> Any:
    """functions/register_steering_file.sql."""
    return await call_function(
        pool,
        scope,
        "register_steering_file",
        (
            p_run_id,
            p_address,
            p_attempt,
            p_generation,
            p_actor,
            p_operation,
            p_ref,
            p_hash,
            p_commit,
        ),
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


async def request_agent_retry(
    pool: LoginPool,
    scope: Scope,
    p_run: UUID | None,
    p_address: str | None,
    p_attempt: int | None,
    p_position: int | None,
    p_actor: UUID | None,
) -> Any:
    """functions/request_agent_retry.sql."""
    return await call_function(
        pool, scope, "request_agent_retry", (p_run, p_address, p_attempt, p_position, p_actor)
    )


async def request_effect_probe(
    pool: LoginPool,
    scope: Scope,
    p_run: UUID | None,
    p_address: str | None,
    p_attempt: int | None,
    p_position: int | None,
    p_actor: UUID | None,
) -> Any:
    """functions/request_effect_probe.sql."""
    return await call_function(
        pool, scope, "request_effect_probe", (p_run, p_address, p_attempt, p_position, p_actor)
    )


async def request_run_stop(
    pool: LoginPool, scope: Scope, p_run_id: UUID | None, p_actor: UUID | None
) -> Any:
    """functions/request_run_stop.sql."""
    return await call_function(pool, scope, "request_run_stop", (p_run_id, p_actor))


async def resolve_checkpoint(
    pool: LoginPool,
    scope: Scope,
    p_run: UUID | None,
    p_address: str | None,
    p_round: int | None,
    p_actor: UUID | None,
    p_operation: str | None,
    p_request: str | None,
    p_hash: str | None,
    p_display: str | None,
    p_act: UUID | None,
    p_key: UUID | None,
    p_action: str | None,
    p_payload: JsonValue | None,
) -> Any:
    """functions/resolve_checkpoint.sql."""
    return await call_function(
        pool,
        scope,
        "resolve_checkpoint",
        (
            p_run,
            p_address,
            p_round,
            p_actor,
            p_operation,
            p_request,
            p_hash,
            p_display,
            p_act,
            p_key,
            p_action,
            p_payload,
        ),
    )


async def resolve_latest_of(
    pool: LoginPool, scope: Scope, p_tenant_id: UUID | None, p_kind: str | None, p_item: str | None
) -> Any:
    """functions/resolve_latest_of.sql."""
    return await call_function(pool, scope, "resolve_latest_of", (p_tenant_id, p_kind, p_item))


async def review_control_preview(
    pool: LoginPool,
    scope: Scope,
    p_run: UUID | None,
    p_task: str | None,
    p_round: int | None,
    p_actor: UUID | None,
    p_action: str | None,
    p_stage: str | None,
) -> Any:
    """functions/review_control_preview.sql."""
    return await call_function(
        pool, scope, "review_control_preview", (p_run, p_task, p_round, p_actor, p_action, p_stage)
    )


async def review_edit_input(
    pool: LoginPool,
    scope: Scope,
    p_run: UUID | None,
    p_task: str | None,
    p_round: int | None,
    p_actor: UUID | None,
    p_parent: UUID | None,
    p_hash: str | None,
    p_size: int | None,
) -> Any:
    """functions/review_edit_input.sql."""
    return await call_function(
        pool,
        scope,
        "review_edit_input",
        (p_run, p_task, p_round, p_actor, p_parent, p_hash, p_size),
    )


async def review_packet_for(
    pool: LoginPool,
    scope: Scope,
    p_run: UUID | None,
    p_address: str | None,
    p_round: int | None,
    p_actor: UUID | None,
) -> Any:
    """functions/review_packet_for.sql."""
    return await call_function(
        pool, scope, "review_packet_for", (p_run, p_address, p_round, p_actor)
    )


async def revoke_approval(
    pool: LoginPool,
    scope: Scope,
    p_approval_id: UUID | None,
    p_reason: str | None,
    p_operation: str | None,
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
            p_operation,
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
    p_operation: str | None,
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
        (
            p_principal_id,
            p_operation,
            p_audit_id,
            p_subject_id,
            p_actor_chain,
            p_authority,
            p_request_id,
        ),
    )


async def rotate_child_window(
    pool: LoginPool,
    scope: Scope,
    p_run_id: UUID | None,
    p_parent: str | None,
    p_attempt: int | None,
    p_session: int | None,
    p_name: str | None,
    p_exchange: int | None,
    p_generation: int | None,
    p_summary: str | None,
) -> Any:
    """functions/rotate_child_window.sql."""
    return await call_function(
        pool,
        scope,
        "rotate_child_window",
        (p_run_id, p_parent, p_attempt, p_session, p_name, p_exchange, p_generation, p_summary),
    )


async def run_memory_enabled(pool: LoginPool, scope: Scope, p_run_id: UUID | None) -> Any:
    """functions/run_memory_enabled.sql."""
    return await call_function(pool, scope, "run_memory_enabled", (p_run_id,))


async def sandbox_transfer(
    pool: LoginPool,
    scope: Scope,
    p_mode: str | None,
    p_actor: UUID | None,
    p_operation: str | None,
    p_steer_operation: str | None,
    p_act: UUID | None,
    p_fields: JsonValue | None,
    p_observed: JsonValue | None,
) -> Any:
    """functions/sandbox_transfer.sql."""
    return await call_function(
        pool,
        scope,
        "sandbox_transfer",
        (p_mode, p_actor, p_operation, p_steer_operation, p_act, p_fields, p_observed),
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
    p_operation: str | None,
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
            p_operation,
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
    p_operation: str | None,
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
            p_operation,
            p_audit_id,
            p_subject_id,
            p_actor_chain,
            p_authority,
            p_request_id,
        ),
    )


async def set_host_ceiling(
    pool: LoginPool,
    scope: Scope,
    p_tenant_id: UUID | None,
    p_hosts: list[str] | None,
    p_operation: str | None,
    p_audit_id: UUID | None,
    p_subject_id: UUID | None,
    p_actor_chain: JsonValue | None,
    p_authority: JsonValue | None,
    p_request_id: str | None,
) -> Any:
    """functions/set_host_ceiling.sql."""
    return await call_function(
        pool,
        scope,
        "set_host_ceiling",
        (
            p_tenant_id,
            p_hosts,
            p_operation,
            p_audit_id,
            p_subject_id,
            p_actor_chain,
            p_authority,
            p_request_id,
        ),
    )


async def set_launch_delegation(
    pool: LoginPool,
    scope: Scope,
    p_person: UUID | None,
    p_act: UUID | None,
    p_key: UUID | None,
    p_operation: str | None,
    p_fields: JsonValue | None,
) -> Any:
    """functions/set_launch_delegation.sql."""
    return await call_function(
        pool, scope, "set_launch_delegation", (p_person, p_act, p_key, p_operation, p_fields)
    )


async def set_record_grant(
    pool: LoginPool,
    scope: Scope,
    p_run_id: UUID | None,
    p_person: UUID | None,
    p_reader: UUID | None,
    p_prefix: str | None,
    p_enabled: bool | None,
    p_purpose: str | None,
) -> Any:
    """functions/set_record_grant.sql."""
    return await call_function(
        pool,
        scope,
        "set_record_grant",
        (p_run_id, p_person, p_reader, p_prefix, p_enabled, p_purpose),
    )


async def set_sandbox_state(
    pool: LoginPool,
    scope: Scope,
    p_tenant_id: UUID | None,
    p_id: str | None,
    p_state: str | None,
    p_exit_address: str | None,
) -> Any:
    """functions/set_sandbox_state.sql."""
    return await call_function(
        pool, scope, "set_sandbox_state", (p_tenant_id, p_id, p_state, p_exit_address)
    )


async def settle_output_candidate(
    pool: LoginPool,
    scope: Scope,
    p_revision_id: UUID | None,
    p_target: str | None,
    p_claim_id: UUID | None,
    p_state: str | None,
    p_receipt: JsonValue | None,
) -> Any:
    """functions/settle_output_candidate.sql."""
    return await call_function(
        pool,
        scope,
        "settle_output_candidate",
        (p_revision_id, p_target, p_claim_id, p_state, p_receipt),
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


async def start_covered_call(
    pool: LoginPool,
    scope: Scope,
    p_run_id: UUID | None,
    p_address: str | None,
    p_attempt: int | None,
    p_plan_hash: str | None,
    p_configuration_hash: str | None,
    p_child: UUID | None,
    p_decision: UUID | None,
    p_operation: str | None,
    p_audit: UUID | None,
    p_document_hash: str | None,
    p_plan_blob: str | None,
    p_per_run_hash: str | None,
    p_hash: str | None,
    p_inputs: JsonValue | None,
) -> Any:
    """functions/start_covered_call.sql."""
    return await call_function(
        pool,
        scope,
        "start_covered_call",
        (
            p_run_id,
            p_address,
            p_attempt,
            p_plan_hash,
            p_configuration_hash,
            p_child,
            p_decision,
            p_operation,
            p_audit,
            p_document_hash,
            p_plan_blob,
            p_per_run_hash,
            p_hash,
            p_inputs,
        ),
    )


async def start_run(
    pool: LoginPool,
    scope: Scope,
    p_run_id: UUID | None,
    p_decision_id: UUID | None,
    p_operation: str | None,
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
            p_operation,
            p_audit_id,
            p_subject_id,
            p_actor_chain,
            p_authority,
            p_request_id,
        ),
    )


async def store_fork_preview(
    pool: LoginPool,
    scope: Scope,
    p_run: UUID | None,
    p_actor: UUID | None,
    p_operation: str | None,
    p_request: str | None,
    p_request_hash: str | None,
    p_plan_hash: str | None,
) -> Any:
    """functions/store_fork_preview.sql."""
    return await call_function(
        pool,
        scope,
        "store_fork_preview",
        (p_run, p_actor, p_operation, p_request, p_request_hash, p_plan_hash),
    )


async def tenant_application(pool: LoginPool, p_tenant_id: UUID | None) -> Any:
    """functions/tenant_application.sql, installation-scoped."""
    return await call_installation_function(pool, "tenant_application", (p_tenant_id,))


async def update_person_catalog(
    pool: LoginPool,
    p_tenant: UUID | None,
    p_person: UUID | None,
    p_before: list[str] | None,
    p_after: list[str] | None,
) -> Any:
    """functions/update_person_catalog.sql, installation-scoped."""
    return await call_installation_function(
        pool, "update_person_catalog", (p_tenant, p_person, p_before, p_after)
    )


async def update_person_operations(
    pool: LoginPool,
    p_tenant: UUID | None,
    p_person: UUID | None,
    p_before: list[str] | None,
    p_after: list[str] | None,
) -> Any:
    """functions/update_person_operations.sql, installation-scoped."""
    return await call_installation_function(
        pool, "update_person_operations", (p_tenant, p_person, p_before, p_after)
    )


async def workflow_person_right(
    pool: LoginPool,
    scope: Scope,
    p_workflow_id: UUID | None,
    p_principal: UUID | None,
    p_right: str | None,
) -> Any:
    """functions/workflow_person_right.sql."""
    return await call_function(
        pool, scope, "workflow_person_right", (p_workflow_id, p_principal, p_right)
    )
