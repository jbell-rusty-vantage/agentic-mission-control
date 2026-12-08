"""Run and unit transactions through the installed contract's generated wrappers."""

from collections.abc import Awaitable, Mapping, Sequence
from dataclasses import asdict
from typing import cast
from uuid import UUID

import asyncpg
from pydantic import TypeAdapter

from mission_control.adapters.postgres.contract_errors import contract_refusal
from mission_control.adapters.postgres.postgres_run_reads import PostgresRunReads
from mission_control.adapters.postgres.scope import Scope
from mission_control.adapters.postgres.wrappers import functions, reads
from mission_control.application.engine.run_ledger import loaded_state
from mission_control.application.launch.launch_rows import LaunchScope
from mission_control.application.ports.run_ledger_port import AppliedWork, LedgerRefusal, TickRecord
from mission_control.domain.engine.canonical_json import Hash, encode_value, hash_canonical
from mission_control.domain.engine.compiler.compile_types import Address
from mission_control.domain.engine.scheduler.decisions import Step
from mission_control.domain.engine.scheduler.slots import decision_argument
from mission_control.domain.engine.scheduler.state import (
    ConditionKind,
    QueueClass,
    RunState,
    SavedOutput,
    SealedValues,
    SettlementClass,
)
from mission_control.domain.engine.sealed_plan import InputRef, SealedPlan, WorkspaceSource
from mission_control.domain.engine.unit_wire import SealedPlanRow, UnitGate, UnitRef
from mission_control.domain.surface.edge_types import JsonValue, TenantId


def _scope(scope: LaunchScope | UnitRef) -> Scope:
    return Scope(TenantId(scope.tenant), scope.application)


async def _guarded[T](call: Awaitable[T]) -> T:
    try:
        return await call
    except asyncpg.PostgresError as error:
        if refusal := contract_refusal(error):
            raise LedgerRefusal(*refusal) from error
        raise


class PostgresRunLedger(PostgresRunReads):
    async def claim_commands(
        self, unit: UnitRef, session: int, token: UUID, driver: tuple[int, int], known: list[str]
    ) -> JsonValue:
        return cast(
            JsonValue,
            await functions.claim_commands(
                self.pool,
                _scope(unit),
                unit.run_id,
                unit.address,
                unit.attempt,
                session,
                token,
                *driver,
                known,
            ),
        )

    async def mark_command_applied(
        self, unit: UnitRef, session: int, received: int, token: UUID, boundary: str
    ) -> JsonValue:
        return cast(
            JsonValue,
            await functions.mark_command_applied(
                self.pool,
                _scope(unit),
                unit.run_id,
                unit.address,
                unit.attempt,
                session,
                received,
                token,
                boundary,
            ),
        )

    async def tick_reply(self, scope: LaunchScope, tick_id: UUID) -> AppliedWork | None:
        rows = await reads.tick_reply(self.pool, _scope(scope), tick_id)
        if not rows:
            return None
        return TypeAdapter(AppliedWork).validate_python(rows[0].work)

    async def clear_hint(self, scope: LaunchScope, run_id: UUID, prefix: str) -> None:
        await _guarded(functions.clear_hint(self.pool, _scope(scope), run_id, prefix))

    async def read_capacity(self) -> Mapping[QueueClass, int]:
        return cast(Mapping[QueueClass, int], await functions.read_capacity(self.pool))

    async def workspace_snapshot(
        self, scope: LaunchScope, run_id: UUID, address: Address, attempt: int
    ) -> WorkspaceSource | None:
        row = await functions.read_workspace_snapshot(
            self.pool, _scope(scope), run_id, address, attempt
        )
        if not isinstance(row, dict):
            return None
        return WorkspaceSource(
            address, attempt, int(str(row["session"])), Hash(str(row["snapshot_hash"]))
        )

    async def sealed_values(
        self, scope: LaunchScope, run_id: UUID
    ) -> tuple[SealedValues, str, Mapping[str, InputRef]] | None:
        rows = await reads.run_sealed_values(self.pool, _scope(scope), run_id)
        if not rows:
            return None
        row = rows[0]
        sealed = TypeAdapter(SealedValues).validate_python(asdict(row))
        inputs = TypeAdapter(tuple[InputRef, ...]).validate_python(row.inputs)
        return sealed, row.graph, {item.name: item for item in inputs}

    async def load_state(self, scope: LaunchScope, run_id: UUID, prefix: str) -> RunState | None:
        row = await functions.load_state(self.pool, _scope(scope), run_id, prefix)
        return loaded_state(run_id, prefix, row)

    async def apply_decisions(
        self,
        scope: LaunchScope,
        run_id: UUID,
        prefix: str,
        tick_id: UUID,
        loaded_position: int,
        step: Step,
        plans: Sequence[SealedPlan],
        record: TickRecord,
        sealed: SealedValues,
    ) -> AppliedWork:
        decisions = decision_argument(step.decisions, step.next_wake, step.more, sealed)
        plan_rows = [
            {"address": p.address, "attempt": p.attempt, "plan_hash": p.hash, "plan": p}
            for p in plans
        ]
        work = await _guarded(
            functions.apply_decisions(
                self.pool,
                _scope(scope),
                run_id,
                prefix,
                tick_id,
                loaded_position,
                cast(JsonValue, decisions),
                cast(JsonValue, encode_value(plan_rows)),
                cast(JsonValue, encode_value(record)),
            )
        )
        return TypeAdapter(AppliedWork).validate_python(work)

    async def unit_gate(self, unit: UnitRef) -> UnitGate:
        rows = await reads.unit_gate(
            self.pool, _scope(unit), unit.run_id, unit.address, unit.attempt
        )
        if not rows:
            return UnitGate(False, None, None, None, None)
        return TypeAdapter(UnitGate).validate_python({"found": True, **asdict(rows[0])})

    async def unit_plan(self, unit: UnitRef) -> SealedPlanRow:
        rows = await reads.unit_plan(
            self.pool, _scope(unit), unit.run_id, unit.address, unit.attempt
        )
        if not rows:
            raise LedgerRefusal("UNIT_UNKNOWN", {"address": unit.address, "attempt": unit.attempt})
        return TypeAdapter(SealedPlanRow).validate_python(asdict(rows[0]))

    async def record_session_started(
        self,
        unit: UnitRef,
        session: int,
        configuration_hash: Hash,
        instruction_hash: Hash,
        tools_hash: Hash,
        placements: Sequence[Mapping[str, JsonValue]],
    ) -> bool:
        return await _guarded(
            functions.record_session_started(
                self.pool,
                _scope(unit),
                unit.run_id,
                unit.address,
                unit.attempt,
                session,
                configuration_hash,
                instruction_hash,
                tools_hash,
                cast(JsonValue, encode_value(placements)),
            )
        )

    async def record_alive(self, unit: UnitRef) -> bool:
        return await _guarded(
            functions.record_alive(self.pool, _scope(unit), unit.run_id, unit.address, unit.attempt)
        )

    async def record_unit_condition(
        self,
        unit: UnitRef,
        session: int,
        wait_id: str,
        condition: ConditionKind,
        workspace_hash: str | None = None,
    ) -> bool:
        if workspace_hash is not None:
            return await _guarded(
                functions.park_budget_unit(
                    self.pool,
                    _scope(unit),
                    unit.run_id,
                    unit.address,
                    unit.attempt,
                    session,
                    wait_id,
                    workspace_hash,
                )
            )
        return await _guarded(
            functions.record_unit_condition(
                self.pool,
                _scope(unit),
                unit.run_id,
                unit.address,
                unit.attempt,
                session,
                wait_id,
                condition,
            )
        )

    async def settle_unit_attempt(
        self, unit: UnitRef, settlement: SettlementClass, outputs: Sequence[SavedOutput]
    ) -> bool:
        saved = cast(
            JsonValue, encode_value({"outputs": sorted(outputs, key=lambda output: output.name)})
        )
        return await _guarded(
            functions.settle_unit_attempt(
                self.pool,
                _scope(unit),
                unit.run_id,
                unit.address,
                unit.attempt,
                settlement,
                saved,
                hash_canonical(saved),
            )
        )

    async def claim_hint(self, unit: UnitRef) -> bool:
        return await _guarded(
            functions.claim_hint(self.pool, _scope(unit), unit.run_id, unit.address)
        )

    async def report_capacity(
        self, process: str, queue_class: QueueClass, slots: int, free: int
    ) -> None:
        await _guarded(functions.report_capacity(self.pool, process, queue_class, slots, free))
