"""The Launch gate's scoped database calls (04, section 7.2)."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from dataclasses import asdict, replace
from datetime import datetime
from typing import Any, cast
from uuid import UUID

import asyncpg
from pydantic import TypeAdapter

from mission_control.adapters.postgres.scope import LoginPool, Scope
from mission_control.adapters.postgres.wrappers import functions, reads
from mission_control.application.launch.launch_refusals import launch_refusal
from mission_control.application.launch.launch_rows import (
    ApprovalView,
    LaunchScope,
    LaunchView,
    SealArguments,
    SealResult,
    ShortCodeTaken,
    StartResult,
)
from mission_control.application.refusals import operation_refusal
from mission_control.domain.engine.canonical_json import Hash, encode_value
from mission_control.domain.engine.compiler.compile_types import Address
from mission_control.domain.engine.compiler.findings import Refusal
from mission_control.domain.engine.compiler.registry.compiler_registries import CompilerRegistries
from mission_control.domain.engine.scheduler.state import RunId
from mission_control.domain.engine.sealed_plan import InputRef, PlanSource
from mission_control.domain.launch.launch_ids import audit_row_id_for, decision_id_for
from mission_control.domain.launch.launch_types import (
    Answer,
    ApprovalId,
    RevokePrincipalReply,
    WorkflowId,
)
from mission_control.domain.launch.run_configuration import canonical_bytes
from mission_control.domain.surface.edge_types import CallContext, JsonValue, PrincipalId
from mission_control.domain.surface.surface_generator import to_json


def _scope(scope: LaunchScope) -> Scope:
    return Scope(scope.tenant, scope.application)


def _audit(call: CallContext) -> tuple[str, UUID, UUID, JsonValue, JsonValue, str]:
    """An act's six audit fields, as the contract's functions take them: the operation's name,
    the audit row's id, the subject, the actor chain, the authority and the request id."""
    operation = call.operation_name()
    return (
        operation,
        audit_row_id_for(call.tenant, operation, call.request_id),
        call.subject,
        to_json(call.actor_chain),
        to_json(call.authority),
        call.request_id,
    )


# The database's own words for a sponsor's money policy at start (internal/open_run_money.sql).
_SPONSOR_REASONS = {
    "sponsor_policy_missing": "missing",
    "sponsor_allocation_refused": "allocation_refused",
}


class PostgresLaunchGate:
    def __init__(self, pool: LoginPool, registries: CompilerRegistries) -> None:
        self.pool = pool
        self.registries = registries

    async def previous_export(
        self, scope: LaunchScope, workflow_id: WorkflowId, reader: PrincipalId, export: str
    ) -> InputRef | None:
        value = await functions.previous_workflow_export(
            self.pool, _scope(scope), workflow_id, reader, export
        )
        if not value:
            return None
        row = cast(dict[str, Any], value)
        digest = Hash(row["hash"])
        source = PlanSource(
            "previous." + export,
            Address(row["address"]),
            "accepted",
            row["output"],
            digest,
            row["size"],
            row["media_type"],
            None,
            row["revision_id"],
            row["revision"],
            row["attempt"],
            row["run"],
            row["terminal_position"],
        )
        return InputRef(export, digest, row["size"], row["media_type"], source)

    async def record_workspace(self, scope: LaunchScope, source: UUID, reader: UUID) -> JsonValue:
        return cast(
            JsonValue,
            await functions.read_record_workspace(self.pool, _scope(scope), source, reader),
        )

    async def launch_view(self, scope: LaunchScope, run_id: RunId) -> LaunchView | None:
        rows = await reads.launch_view(self.pool, _scope(scope), run_id)
        if not rows:
            return None
        values = asdict(rows[0])
        values["sponsor"] = values.pop("sponsor_id")
        return TypeAdapter(LaunchView).validate_python(values)

    async def approval_view(
        self, scope: LaunchScope, approval_id: ApprovalId
    ) -> ApprovalView | None:
        rows = await reads.approval_view(self.pool, _scope(scope), approval_id)
        return TypeAdapter(ApprovalView).validate_python(asdict(rows[0])) if rows else None

    async def last_approved_configuration(
        self,
        scope: LaunchScope,
        workflow_id: WorkflowId,
        person: PrincipalId,
    ) -> Hash | None:
        rows = await reads.last_approved_configuration(
            self.pool, _scope(scope), workflow_id, person
        )
        return Hash(rows[0].document_hash) if rows else None

    async def seal(
        self, scope: LaunchScope, seal: SealArguments, call: CallContext
    ) -> SealResult | Refusal:
        stable, hashes, per_run = seal.config.stable, seal.config.hashes, seal.config.per_run
        engine = per_run.sealed
        graph = cast(dict[str, object], encode_value(seal.graph))
        del graph["hash"]
        stage_configurations = {
            address: stage.configuration_hash
            for address, stage in stable.stages.items()
            if stage.configuration_hash is not None
        }
        try:
            result = await functions.seal_configuration(
                self.pool,
                _scope(scope),
                seal.run_id,
                seal.approval_id,
                seal.short_code,
                stable.workflow_id,
                seal.owner,
                seal.config.version,
                hashes.hash,
                hashes.stable_hash,
                hashes.per_run_hash,
                seal.document_hash,
                seal.plan_hash,
                seal.renderer_version,
                stable.manifest_hash,
                stable.lock_hash,
                seal.check_result,
                stable.graph_hash,
                stable.compile_product_hash,
                stable.forecast_hash,
                stable.scheduler,
                engine.scope_width,
                engine.silence_bound_s,
                engine.reconcile_interval_s,
                engine.admission_batch,
                engine.fairness,
                list(seal.blobs),
                seal.parent_run_id,
                seal.root_run_id,
                canonical_bytes(graph).decode("utf-8"),
                to_json(stage_configurations),
                to_json(per_run.inputs),
                seal.lapses_at,
                *_audit(call),
                to_json({**seal.audit_inputs, "memory_enabled": per_run.memory_enabled}),
            )
        except asyncpg.PostgresError as error:
            if getattr(error, "sqlstate", None) == "MC400" and error.message == "CATALOG_MOVED":
                moved = json.loads(error.detail)["moved"]
                finding = operation_refusal(
                    self.registries, "CATALOG_MOVED", document=stable.lock_hash
                )
                return replace(finding, what=", ".join(moved))
            if (
                getattr(error, "sqlstate", None) == "MC499"
                and getattr(error, "message", None) == "short_code_taken"
            ):
                raise ShortCodeTaken from error
            raise
        return TypeAdapter(SealResult).validate_python(result)

    async def _guarded(
        self,
        awaitable: Awaitable[Any],
        call: CallContext,
        view: Callable[[], Awaitable[LaunchView | ApprovalView | None]],
    ) -> Any:
        try:
            return await awaitable
        except asyncpg.PostgresError as error:
            message = getattr(error, "message", None)
            if getattr(error, "sqlstate", None) == "MC599" and message in _SPONSOR_REASONS:
                # A money ceiling with no room under the sponsor's policy is the caller's to
                # resolve, not an internal fault (2026-12-10: it reached agents as INTERNAL_ERROR).
                row = await view()
                return launch_refusal(
                    self.registries,
                    "SPONSOR_POLICY_REQUIRED",
                    _SPONSOR_REASONS[message],
                    {
                        "run_id": getattr(row, "run_id", "") if row else "",
                        "sponsor": (
                            getattr(row, "sponsor", None) or getattr(row, "answered_by", None)
                            if row
                            else None
                        )
                        or "the approver",
                    },
                    operation=call.operation_name(),
                    document=row.configuration_hash if row else None,
                )
            if getattr(error, "sqlstate", None) != "MC400":
                raise
            detail = json.loads(getattr(error, "detail", None) or "{}")
            for key in ("opened_at", "answered_at", "revoked_at", "used_at", "lapses_at"):
                if detail.get(key) is not None:
                    detail[key] = datetime.fromisoformat(detail[key])
            row = await view()
            return launch_refusal(
                self.registries,
                str(getattr(error, "message", None)),
                detail.get("reason"),
                detail,
                operation=call.operation_name(),
                document=row.configuration_hash if row else None,
            )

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
    ) -> ApprovalView | Refusal:
        result = await self._guarded(
            functions.record_approval(
                self.pool,
                _scope(scope),
                approval_id,
                answer,
                configuration_hash,
                plan_hash,
                renderer_version,
                lapses_at,
                *_audit(call),
            ),
            call,
            lambda: self.approval_view(scope, approval_id),
        )
        return (
            result
            if isinstance(result, Refusal)
            else TypeAdapter(ApprovalView).validate_python(result)
        )

    async def revoke_approval(
        self,
        scope: LaunchScope,
        approval_id: ApprovalId,
        reason: str | None,
        call: CallContext,
    ) -> ApprovalView | Refusal:
        result = await self._guarded(
            functions.revoke_approval(
                self.pool,
                _scope(scope),
                approval_id,
                reason,
                *_audit(call),
            ),
            call,
            lambda: self.approval_view(scope, approval_id),
        )
        return (
            result
            if isinstance(result, Refusal)
            else TypeAdapter(ApprovalView).validate_python(result)
        )

    async def start_run(
        self, scope: LaunchScope, run_id: RunId, call: CallContext
    ) -> StartResult | Refusal:
        result = await self._guarded(
            functions.start_run(
                self.pool,
                _scope(scope),
                run_id,
                decision_id_for(call.tenant, run_id),
                *_audit(call),
            ),
            call,
            lambda: self.launch_view(scope, run_id),
        )
        if isinstance(result, Refusal):
            return result
        result["sponsor"] = result.pop("sponsor_id")
        return TypeAdapter(StartResult).validate_python(result)

    async def revoke_principal(
        self,
        scope: LaunchScope,
        principal: PrincipalId,
        call: CallContext,
    ) -> RevokePrincipalReply:
        result = await functions.revoke_principal(
            self.pool,
            _scope(scope),
            principal,
            *_audit(call),
        )
        return TypeAdapter(RevokePrincipalReply).validate_python(
            {
                "principal_id": principal,
                "revoked_at": None,
                **result,
            }
        )
