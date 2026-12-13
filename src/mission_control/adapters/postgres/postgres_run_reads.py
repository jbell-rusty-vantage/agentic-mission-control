"""Read run and unit projections from the tenant-scoped contract (05, section 7.11)."""

from dataclasses import asdict, replace
from typing import Any, cast
from uuid import UUID, uuid5

from pydantic import TypeAdapter

from mission_control.adapters.postgres.scope import LoginPool, Scope
from mission_control.adapters.postgres.wrappers import functions, reads
from mission_control.application.engine.fork_groups import CompareLines, ForkStart, LineChoice
from mission_control.application.engine.fork_plans import ForkSource
from mission_control.application.engine.review_inputs import ControlPreview, EditCandidate
from mission_control.application.engine.run_reads import (
    ExtendLimitRequest,
    LimitReply,
    ListUnitsReply,
    ListUnitsRequest,
    ProbeEffectReply,
    ProbeEffectRequest,
    PublicationStatus,
    RetryAgentReply,
    RetryAgentRequest,
    ShowRunReply,
    StopRunReply,
    UnitLine,
)
from mission_control.application.engine.steering import (
    Command,
    CommandLookup,
    CommandTarget,
    MoneyLookup,
    MoneyPolicy,
)
from mission_control.application.engine.task_rounds import (
    PacketReply,
    PacketRequest,
    ReviewDecision,
)
from mission_control.application.launch.launch_rows import LaunchScope
from mission_control.domain.engine.canonical_json import hash_canonical
from mission_control.domain.engine.scheduler.state import RunId, UnitStatus
from mission_control.domain.launch.launch_ids import audit_row_id_for, decision_id_for
from mission_control.domain.surface.edge_types import CallContext
from mission_control.domain.surface.operation_spec import Page
from mission_control.domain.surface.surface_generator import to_json


class PostgresRunReads:
    def __init__(self, pool: LoginPool, *, start_operation: str | None = None) -> None:
        self.pool = pool
        # The launch start's published name, which a fork's start rows are audited under. Only
        # the API starts forks, so only its ledger is given it; adapters import no specs.
        self.start_operation = start_operation

    async def edit_candidate(
        self, call: CallContext, req: EditCandidate, digest: str | None, size: int
    ) -> dict[str, Any] | None:
        return cast(
            dict[str, Any] | None,
            await functions.review_edit_input(
                self.pool,
                Scope(call.tenant, call.application),
                req.run_id,
                req.address,
                req.round,
                call.actor_chain[-1].principal,
                req.parent,
                digest,
                size,
            ),
        )

    async def preview_control(
        self, call: CallContext, req: ControlPreview
    ) -> dict[str, Any] | None:
        return cast(
            dict[str, Any] | None,
            await functions.review_control_preview(
                self.pool,
                Scope(call.tenant, call.application),
                req.run_id,
                req.address,
                req.round,
                call.actor_chain[-1].principal,
                req.action,
                req.stage,
            ),
        )

    async def resolve_review(
        self,
        call: CallContext,
        run_id: UUID,
        address: str,
        key: UUID,
        act: UUID,
        decision: ReviewDecision,
    ) -> dict[str, Any] | None:
        return cast(
            dict[str, Any] | None,
            await functions.resolve_checkpoint(
                self.pool,
                Scope(call.tenant, call.application),
                run_id,
                address,
                decision.round,
                call.actor_chain[-1].principal,
                call.operation_name(),
                decision.decision_id,
                hash_canonical(decision),
                decision.packet_hash,
                act,
                key,
                decision.action,
                dict(decision.payload),
            ),
        )

    async def start_fork(
        self, call: CallContext, req: ForkStart, text: str, address: str
    ) -> dict[str, Any] | None:
        if self.start_operation is None:
            raise RuntimeError("A fork starts runs only through a ledger given the start's name")
        launches = []
        for d in req.destinations:
            request = str(uuid5(req.plan_ref, str(d.run_id)))
            launches.append(
                {
                    "run_id": str(d.run_id),
                    "request": request,
                    "audit": str(audit_row_id_for(call.tenant, self.start_operation, request)),
                    "decision": str(decision_id_for(call.tenant, RunId(d.run_id))),
                    "thread": str(uuid5(d.run_id, f"{address}/attempt:1/session:1")),
                }
            )
        return cast(
            dict[str, Any] | None,
            await functions.fork_group_start(
                self.pool,
                Scope(call.tenant, call.application),
                req.plan_ref,
                req.plan_hash,
                call.actor_chain[-1].principal,
                call.operation_name(),
                self.start_operation,
                UUID(str(call.authority["act"])),
                UUID(str(call.authority["passkey"])),
                to_json(req.destinations),
                text,
                to_json(launches),
                to_json(call.actor_chain),
                to_json(call.authority),
            ),
        )

    async def compare_fork(self, call: CallContext, req: CompareLines) -> dict[str, Any] | None:
        return cast(
            dict[str, Any] | None,
            await functions.compare_fork_judge(
                self.pool,
                Scope(call.tenant, call.application),
                req.left,
                req.right,
                req.snapshot_ref,
                call.actor_chain[-1].principal,
                req.judge_run,
                req.left_revision,
                req.right_revision,
            ),
        )

    async def choose_fork(self, call: CallContext, req: LineChoice) -> dict[str, Any] | None:
        return cast(
            dict[str, Any] | None,
            await functions.choose_fork_line(
                self.pool,
                Scope(call.tenant, call.application),
                req.group,
                req.destination,
                req.expected_generation,
                call.actor_chain[-1].principal,
                call.operation_name(),
                UUID(str(call.authority["act"])),
                UUID(str(call.authority["passkey"])),
            ),
        )

    async def fork_source(self, call: CallContext, source: ForkSource) -> dict[str, Any] | None:
        return cast(
            dict[str, Any] | None,
            await functions.read_fork_source(
                self.pool,
                Scope(call.tenant, call.application),
                source.run_id,
                call.actor_chain[-1].principal,
                call.operation_name(),
                source.address,
                source.attempt,
                source.generation,
                source.entry,
                source.position,
            ),
        )

    async def store_preview(
        self, call: CallContext, run_id: UUID, request_hash: str, plan_hash: str
    ) -> dict[str, Any] | None:
        return cast(
            dict[str, Any] | None,
            await functions.store_fork_preview(
                self.pool,
                Scope(call.tenant, call.application),
                run_id,
                call.actor_chain[-1].principal,
                call.operation_name(),
                call.request_id,
                request_hash,
                plan_hash,
            ),
        )

    async def read_command(self, call: CallContext, query: CommandLookup) -> dict[str, Any]:
        return cast(
            dict[str, Any],
            await functions.read_command(
                self.pool,
                Scope(call.tenant, call.application),
                query.run_id,
                call.actor_chain[-1].principal,
                query.sender,
                query.id,
            ),
        )

    async def money_account(self, call: CallContext, query: MoneyLookup) -> dict[str, Any]:
        return cast(
            dict[str, Any],
            await functions.read_money_account(
                self.pool,
                Scope(call.tenant, call.application),
                query.run_id,
                call.actor_chain[-1].principal,
                call.operation_name(),
                query.after,
                query.through,
            ),
        )

    async def configure_policy(self, call: CallContext, policy: MoneyPolicy) -> dict[str, Any]:
        return cast(
            dict[str, Any],
            await functions.configure_money_policy(
                self.pool,
                Scope(call.tenant, call.application),
                call.actor_chain[-1].principal,
                policy.expected_version,
                policy.maximum_usd,
                policy.price_ref,
                policy.usd_per_token,
            ),
        )

    async def context_file(
        self, call: CallContext, target: CommandTarget, ref: str, digest: str, commit: bool
    ) -> dict[str, Any]:
        return cast(
            dict[str, Any],
            await functions.register_steering_file(
                self.pool,
                Scope(call.tenant, call.application),
                target.run_id,
                target.address,
                target.attempt,
                target.generation,
                call.actor_chain[-1].principal,
                call.operation_name(),
                ref,
                digest,
                commit,
            ),
        )

    async def accept_command(
        self, call: CallContext, command: Command, digest: str
    ) -> dict[str, Any]:
        target = command.target
        receive = (
            functions.apply_control_command
            if command.kind in {"pause", "resume", "stop", "raise_budget"}
            else functions.accept_command
        )
        return cast(
            dict[str, Any],
            await receive(
                self.pool,
                Scope(call.tenant, call.application),
                target.run_id,
                target.address,
                target.attempt,
                target.generation,
                call.actor_chain[-1].principal,
                call.operation_name(),
                call.request_id,
                command.kind,
                dict(command.payload),
                digest,
            ),
        )

    async def task_round(self, call: CallContext, request: PacketRequest) -> PacketReply | None:
        rows = await reads.read_task_round(
            self.pool,
            Scope(call.tenant, call.application),
            request.run_id,
            request.address,
            request.round,
            call.actor_chain[-1].principal,
        )
        return TypeAdapter(PacketReply).validate_python(asdict(rows[0])) if rows else None

    async def probe_effect(
        self, call: CallContext, request: ProbeEffectRequest
    ) -> ProbeEffectReply | None:
        row = await functions.request_effect_probe(
            self.pool,
            Scope(call.tenant, call.application),
            request.run_id,
            request.address,
            request.attempt,
            request.position,
            call.actor_chain[-1].principal,
        )
        if not row:
            return None
        return ProbeEffectReply(
            UUID(row["run_id"]),
            row["address"],
            row["attempt"],
            row["probe_attempt"],
            row["original_attempt"],
            UUID(row["key"]),
            row["input_hash"],
            row["position"],
        )

    async def retry_agent(
        self, call: CallContext, request: RetryAgentRequest
    ) -> RetryAgentReply | None:
        row = await functions.request_agent_retry(
            self.pool,
            Scope(call.tenant, call.application),
            request.run_id,
            request.address,
            request.attempt,
            request.position,
            call.actor_chain[-1].principal,
        )
        if not row:
            return None
        return RetryAgentReply(
            UUID(row["run_id"]),
            row["address"],
            row["attempt"],
            row["next_attempt"],
            row["prior_plan_hash"],
            row["configuration_hash"],
            row["position"],
        )

    async def extend_limit(
        self, call: CallContext, request: ExtendLimitRequest
    ) -> LimitReply | None:
        row = await functions.extend_container_limit(
            self.pool,
            Scope(call.tenant, call.application),
            request.run_id,
            request.address,
            request.position,
            request.limit,
            call.actor_chain[-1].principal,
        )
        return LimitReply("accepted", row) if row else None

    async def request_stop(self, call: CallContext, run_id: UUID) -> StopRunReply | None:
        row = await functions.request_run_stop(
            self.pool,
            Scope(call.tenant, call.application),
            run_id,
            call.actor_chain[-1].principal,
        )
        return TypeAdapter(StopRunReply).validate_python(row) if row else None

    async def show_run(self, scope: LaunchScope, run_id: UUID) -> ShowRunReply | None:
        overview = await self.run_overview(scope, run_id)
        if overview is None or overview.status != "ended" or not overview.accepted:
            return overview
        rows = await functions.read_export_deliveries(
            self.pool, Scope(scope.tenant, scope.application), run_id
        )
        return replace(
            overview, publications=TypeAdapter(tuple[PublicationStatus, ...]).validate_python(rows)
        )

    async def run_overview(self, scope: LaunchScope, run_id: UUID) -> ShowRunReply | None:
        rows = await reads.run_overview(self.pool, Scope(scope.tenant, scope.application), run_id)
        return TypeAdapter(ShowRunReply).validate_python(asdict(rows[0])) if rows else None

    async def list_units(
        self, scope: LaunchScope, request: ListUnitsRequest
    ) -> ListUnitsReply | None:
        units = await self.run_units(
            scope, request.run_id, request.status, request.after, request.limit + 1
        )
        if not units and not await self.run_overview(scope, request.run_id):
            return None
        shown = units[: request.limit]
        after_last = shown[-1].address if len(units) > request.limit else None
        return ListUnitsReply(
            request.run_id,
            shown,
            Page(after_last, returned=len(shown), more=after_last is not None),
        )

    async def run_units(
        self,
        scope: LaunchScope,
        run_id: UUID,
        status: UnitStatus | None,
        after: str | None,
        limit: int,
    ) -> tuple[UnitLine, ...]:
        rows = await reads.run_units(
            self.pool, Scope(scope.tenant, scope.application), run_id, status, after, limit
        )
        return tuple(TypeAdapter(UnitLine).validate_python(asdict(row)) for row in rows)
