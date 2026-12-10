"""Seal a checked manifest, record its approval and start its run (04 A1, A4 and A5)."""

import logging
import re
import secrets
from collections.abc import Callable, Mapping
from dataclasses import asdict
from datetime import UTC
from typing import Any, Protocol, get_args
from uuid import UUID

from mission_control.application.authoring.draft_check import DraftCheck, Refused
from mission_control.application.authoring.operation_refusal import operation_refusal
from mission_control.application.authoring.world_reader import CatalogReads, WorldUnavailable
from mission_control.application.edge.edge_codes import request_invalid
from mission_control.application.edge.request_verifier import Clock
from mission_control.application.launch.launch_refusals import launch_refusal
from mission_control.application.launch.launch_rows import (
    LaunchRows,
    LaunchView,
    SealArguments,
    ShortCodeTaken,
    scope_of,
)
from mission_control.application.launch.seal_preparation import (
    InvalidInputs,
    SealBlobs,
    prepare_seal,
)
from mission_control.application.ports.catalog_port import PutResult
from mission_control.application.ports.run_starter_port import RunStarterPort
from mission_control.domain.engine.canonical_json import Hash, encode_value, write_canonical
from mission_control.domain.engine.compiler.findings import Refusal
from mission_control.domain.engine.unit_wire import RunInput
from mission_control.domain.launch import launch_types as t
from mission_control.domain.launch.approval_states import start_refusal
from mission_control.domain.launch.audit_masking import mask_inputs
from mission_control.domain.launch.launch_ids import approval_id_for, run_id_for
from mission_control.domain.launch.plan_rendering import decode_plan
from mission_control.domain.surface.edge_types import CallContext, JsonValue

SECTIONS: tuple[t.PlanSection, ...] = get_args(t.PlanSection)
logger = logging.getLogger(__name__)


def draw_short_code() -> str:
    return "".join(secrets.choice(t.SHORT_CODE_ALPHABET) for _ in range(t.SHORT_CODE_LENGTH))


def approval_link(api_url: str, approval: t.ApprovalId) -> str:
    return f"{api_url.rstrip('/')}/approvals/{approval}"


class LaunchCatalog(CatalogReads, Protocol):
    async def put_published_workflow(
        self, call: CallContext, ref: str, body: Mapping[str, JsonValue]
    ) -> PutResult: ...


class LaunchGate:
    def __init__(
        self,
        draft_check: DraftCheck,
        catalog: LaunchCatalog,
        blobs: SealBlobs,
        rows: LaunchRows,
        runs: RunStarterPort,
        clock: Clock,
        settings: t.LaunchSettings,
        draw: Callable[[], str] = draw_short_code,
    ) -> None:
        self.draft_check = draft_check
        self.catalog = catalog
        self.blobs = blobs
        self.rows = rows
        self.runs = runs
        self.clock = clock
        self.settings = settings
        self.draw = draw
        self.registries = draft_check.compiler.registries

    async def _sealed_reply(self, call: CallContext, view: LaunchView) -> t.SubmitReply:
        plan = decode_plan(await self.blobs.get(call.tenant, view.plan_hash))
        if view.approval_id is None or view.approval_state is None or view.short_code is None:
            raise ValueError("The sealed run has no one-start approval")
        return t.SubmitReply(
            view.run_id,
            view.workflow_id,
            view.approval_id,
            view.approval_state,
            view.configuration_hash,
            view.plan_hash,
            {s: len(getattr(plan, s)) for s in SECTIONS},
            () if call.authority.get("grant") == "scoped" else plan.changed,
            approval_link(self.settings.api_url, view.approval_id),
            view.short_code,
        )

    async def submit(
        self,
        manifest: bytes,
        workflow_id: t.WorkflowId,
        lock_hash: Hash,
        inputs: Mapping[str, JsonValue],
        call: CallContext,
        record_source: UUID | None = None,
        memory_enabled: bool = True,
    ) -> t.SubmitReply | tuple[Refusal, ...]:
        scope = scope_of(call)
        run_id = run_id_for(call.tenant, call.request_id)
        approval_id = approval_id_for(call.tenant, call.request_id)
        existing = await self.rows.launch_view(scope, run_id)
        if existing:
            return await self._sealed_reply(call, existing)
        try:
            out = await self.draft_check.prepare_submission(
                manifest, lock_hash, workflow_id, call.catalog_principal, call
            )
        except WorldUnavailable as error:
            return (operation_refusal(self.registries, "WORLD_UNAVAILABLE", error.reason),)
        if isinstance(out, Refused):
            return tuple(out.refusals)
        archive = None
        needs_archive = any(
            "records" in binding.sources
            for stage in out.graph.stages.values()
            for binding in stage.bindings
        )
        if needs_archive and record_source is not None:
            archive = await self.rows.record_workspace(
                scope, record_source, call.actor_chain[-1].principal
            )
        if needs_archive != (record_source is not None) or (needs_archive and archive is None):
            return (
                launch_refusal(
                    self.registries,
                    "INPUTS_INVALID",
                    "missing" if needs_archive else "unknown",
                    {"input": "record_source"},
                    operation="submit",
                ),
            )
        prepared = await prepare_seal(
            out,
            manifest,
            inputs,
            call,
            run_id,
            self.clock.now().astimezone(UTC).date().isoformat(),
            self.settings,
            self.catalog,
            self.blobs,
            lambda: self.rows.last_approved_configuration(scope, workflow_id, call.subject),
            archive,
            memory_enabled,
            lambda export: self.rows.previous_export(
                scope, workflow_id, call.actor_chain[-1].principal, export
            ),
        )
        if isinstance(prepared, InvalidInputs):
            return tuple(
                launch_refusal(
                    self.registries, "INPUTS_INVALID", reason, {"input": name}, operation="submit"
                )
                for reason, name in prepared.issues
            )
        audit = mask_inputs(
            {
                "manifest": None,
                "workflow_id": str(workflow_id),
                "lock_hash": lock_hash,
                "inputs": dict(inputs),
                "memory_enabled": memory_enabled,
            },
            "manifest",
            manifest,
        )
        for _ in range(3):
            seal = SealArguments(
                run_id,
                approval_id,
                self.draw(),
                call.subject,
                prepared.config,
                prepared.document_hash,
                prepared.plan_hash,
                t.RENDERER_VERSION,
                out.check_result,
                prepared.blob_hashes,
                None,
                run_id,
                out.graph,
                self.clock.now() + t.PENDING_LIFE,
                audit,
            )
            try:
                result = await self.rows.seal(scope, seal, call)
            except ShortCodeTaken:
                logger.info("short_code_taken request_id=%s", call.request_id)
                continue
            if isinstance(result, Refusal):
                return (result,)
            if result.created:
                plan = prepared.plan
                return t.SubmitReply(
                    run_id,
                    workflow_id,
                    result.approval_id,
                    "pending",
                    result.configuration_hash,
                    result.plan_hash,
                    {s: len(getattr(plan, s)) for s in SECTIONS},
                    () if call.authority.get("grant") == "scoped" else plan.changed,
                    approval_link(self.settings.api_url, result.approval_id),
                    result.short_code,
                )
            first = await self.rows.launch_view(scope, run_id)
            if first is None:
                raise ValueError("The first seal is missing")
            return await self._sealed_reply(call, first)
        raise RuntimeError("Three short code collisions")

    async def show_launch_plan(
        self, call: CallContext, request: t.ShowLaunchPlanRequest
    ) -> t.ShowLaunchPlanReply | Refusal:
        if not 1 <= request.max_chars <= t.PLAN_READ_MAX:
            return request_invalid(
                "show_launch_plan",
                "wrong_type",
                field="max_chars",
                expected=f"an integer between 1 and {t.PLAN_READ_MAX}",
            )
        row = await self.rows.launch_view(scope_of(call), request.run_id)
        if row is None:
            return launch_refusal(
                self.registries,
                "RUN_NOT_PENDING",
                "unknown",
                {"run_id": request.run_id},
                operation="show_launch_plan",
            )
        plan = decode_plan(await self.blobs.get(call.tenant, row.plan_hash))
        sections: dict[str, Any] = {}
        left = []
        size = 0
        full = False
        for section in SECTIONS:
            if request.sections and section not in request.sections:
                sections[section] = None
                continue
            lines = getattr(plan, section)
            count = 0
            for line in lines:
                cost = len(write_canonical(encode_value(line)).decode("utf-8"))
                if full or size + cost > request.max_chars:
                    full = True
                    break
                count += 1
                size += cost
            sections[section] = lines[:count]
            if count < len(lines):
                left.append(t.LeftOut(section, len(lines) - count))
        return t.ShowLaunchPlanReply(
            row.run_id,
            row.configuration_hash,
            row.plan_hash,
            row.renderer_version,
            size,
            tuple(left),
            **sections,
        )

    async def show_approval(
        self, call: CallContext, request: t.ShowApprovalRequest
    ) -> t.ShowApprovalReply | Refusal:
        row = await self.rows.approval_view(scope_of(call), request.approval_id)
        if row is None:
            return launch_refusal(
                self.registries,
                "APPROVAL_NOT_PENDING",
                "unknown",
                {"approval_id": request.approval_id},
                operation="show_approval",
            )
        return t.ShowApprovalReply(
            row.approval_id,
            row.kind,
            row.state,
            row.short_code,
            approval_link(self.settings.api_url, row.approval_id),
            row.run_id,
            row.configuration_hash,
            row.plan_hash,
            row.renderer_version,
            row.lapses_at,
            row.answer,
            row.answered_by,
            row.answered_at,
        )

    async def approve(
        self, call: CallContext, request: t.ApproveRequest
    ) -> t.ApproveReply | Refusal:
        for field in ("configuration_hash", "plan_hash"):
            if not re.fullmatch(r"sha256:[0-9a-f]{64}", getattr(request, field)):
                return request_invalid(
                    "approve", "wrong_type", field=field, expected="a sha256 hash"
                )
        scope = scope_of(call)
        view = await self.rows.approval_view(scope, request.approval_id)
        life = t.STANDING_LIFE if view and view.kind == "standing" else t.ONE_START_LIFE
        row = await self.rows.record_approval(
            scope,
            request.approval_id,
            request.answer,
            request.configuration_hash,
            request.plan_hash,
            request.renderer_version,
            self.clock.now() + life,
            call,
        )
        if isinstance(row, Refusal):
            return row
        if row.answered_at is None:
            raise ValueError("The answered approval has no answer time")
        return t.ApproveReply(row.approval_id, row.state, row.answered_at, row.lapses_at)

    async def revoke_approval(
        self, call: CallContext, request: t.RevokeApprovalRequest
    ) -> t.RevokeApprovalReply | Refusal:
        row = await self.rows.revoke_approval(
            scope_of(call), request.approval_id, request.reason, call
        )
        if isinstance(row, Refusal):
            return row
        if row.revoked_at is None:
            raise ValueError("The revoked approval has no revocation time")
        return t.RevokeApprovalReply(row.approval_id, "revoked", row.revoked_at)

    async def start(self, call: CallContext, request: t.StartRequest) -> t.StartReply | Refusal:
        scope = scope_of(call)
        view = await self.rows.launch_view(scope, request.run_id)
        if view is None:
            return launch_refusal(
                self.registries,
                "RUN_NOT_PENDING",
                "unknown",
                {"run_id": request.run_id},
                operation="start",
            )
        if view.run_status == "ended":
            return launch_refusal(
                self.registries,
                "RUN_NOT_PENDING",
                "ended",
                asdict(view),
                operation="start",
                document=view.configuration_hash,
            )
        if view.run_status == "pending":
            facts = None
            if (
                view.approval_id
                and view.approval_stored_state
                and view.lapses_at
                and view.approval_hash
            ):
                facts = t.ApprovalFacts(
                    view.approval_id,
                    view.approval_stored_state,
                    view.lapses_at,
                    view.approval_hash,
                    view.answer,
                )
            refusal = start_refusal(facts, view.configuration_hash, self.clock.now())
            if refusal:
                detail = {
                    **asdict(view),
                    "approved_hash": view.approval_hash,
                    "named_hash": view.configuration_hash,
                }
                return launch_refusal(
                    self.registries,
                    *refusal,
                    detail,
                    operation="start",
                    document=view.configuration_hash,
                )
        result = await self.rows.start_run(scope, request.run_id, call)
        if isinstance(result, Refusal):
            return result
        workflow = await self.runs.start(
            RunInput(request.run_id, call.tenant, call.application, "")
        )
        return t.StartReply(
            result.run_id,
            result.decision_id,
            result.decision_kind,
            result.sponsor,
            result.repeated,
            workflow,
        )

    async def revoke_principal(
        self, call: CallContext, request: t.RevokePrincipalRequest
    ) -> t.RevokePrincipalReply:
        return await self.rows.revoke_principal(scope_of(call), request.principal_id, call)
