"""Render the same launch refusal for the pre-check and the transactional guard."""

from collections.abc import Mapping
from dataclasses import replace
from datetime import UTC, datetime

from mission_control.application.authoring.operation_refusal import operation_refusal
from mission_control.domain.engine.canonical_json import Hash
from mission_control.domain.engine.compiler.findings import Refusal
from mission_control.domain.engine.compiler.registry.compiler_registries import CompilerRegistries
from mission_control.domain.launch.launch_types import ONE_START_LIFE, PENDING_LIFE

_WHY = {
    (
        "APPROVAL_REQUIRED",
        "pending",
    ): (
        "The run's approval {approval_id} is pending; no person has approved "
        "hash {configuration_hash}, and no standing approval, rule, covering "
        "decision or override lets it start."
    ),
    (
        "APPROVAL_REQUIRED",
        "no_approval",
    ): (
        "No approval names hash {configuration_hash}, and no standing "
        "approval, rule, covering decision or override lets it start."
    ),
    (
        "APPROVAL_NOT_PENDING",
        "answered",
    ): (
        "The approval was answered {answer} by {answered_by} at "
        "{answered_at}; the first committed answer wins."
    ),
    ("APPROVAL_NOT_PENDING", "unknown"): "No approval {approval_id} is in your tenant.",
    (
        "APPROVAL_USED",
        None,
    ): (
        "The approval was used at {used_at} to start run {run_id}; an "
        "approval for one start is used once."
    ),
    (
        "APPROVAL_LAPSED",
        "unanswered",
    ): "The approval was opened at {opened_at} and not answered within {PENDING_LIFE}.",
    (
        "APPROVAL_LAPSED",
        "unused",
    ): "The approval was given at {answered_at} and not used within {ONE_START_LIFE}.",
    ("APPROVAL_REVOKED", "declined"): "{answered_by} answered no at {answered_at}.",
    ("APPROVAL_REVOKED", "revoked"): "{revoked_by} revoked the approval at {revoked_at}.",
    (
        "CONFIGURATION_MISMATCH",
        "configuration",
    ): "The approval is for hash {approved_hash}; the hash named is {named_hash}.",
    (
        "CONFIGURATION_MISMATCH",
        "plan",
    ): (
        "The launch plan shown was {named_plan_hash} at renderer "
        "{named_renderer_version}; the run's launch plan is {plan_hash} at "
        "renderer {renderer_version}."
    ),
    (
        "SPONSOR_POLICY_REQUIRED",
        "missing",
    ): ("Run {run_id} has a money ceiling, and its sponsor {sponsor} has set no money policy."),
    (
        "SPONSOR_POLICY_REQUIRED",
        "allocation_refused",
    ): (
        "Run {run_id}'s money ceiling does not fit in what its sponsor {sponsor}'s policy has "
        "left beside the sponsor's other open runs."
    ),
    ("RUN_NOT_PENDING", "ended"): "Run {run_id} has ended: {run_result}.",
    ("RUN_NOT_PENDING", "unknown"): "No run {run_id} is in your tenant.",
    (
        "INPUTS_INVALID",
        "missing",
    ): (
        "The workflow declares the input {input}, which is required, and the "
        "request gives it no value."
    ),
    ("INPUTS_INVALID", "unknown"): "The workflow declares no input {input}.",
    ("INPUTS_INVALID", "schema"): "The supplied value for {input} fails its pinned input schema.",
    (
        "INPUTS_INVALID",
        "too_large",
    ): "The stored byte length of {input} exceeds its declared maximum.",
}


def launch_refusal(
    registries: CompilerRegistries,
    code: str,
    reason: str | None,
    detail: Mapping[str, object],
    *,
    operation: str,
    document: Hash | None = None,
) -> Refusal:
    values = {
        key: value.astimezone(UTC).isoformat().replace("+00:00", "Z")
        if isinstance(value, datetime)
        else str(value)
        for key, value in detail.items()
    }
    values["PENDING_LIFE"] = f"{PENDING_LIFE.days} days"
    values["ONE_START_LIFE"] = f"{int(ONE_START_LIFE.total_seconds() // 3600)} hours"
    refusal = operation_refusal(
        registries, code, reason, document=document, why=_WHY[code, reason].format_map(values)
    )
    return replace(refusal, what=f"{operation}: {refusal.what}")
