"""Persist a covered child launch and cancellation under the current unit's tenant."""

from typing import cast
from uuid import UUID, uuid5

from mission_control.adapters.postgres.scope import LoginPool, Scope
from mission_control.adapters.postgres.wrappers import functions
from mission_control.application.engine.covered_launch import ChildSeal
from mission_control.domain.engine.canonical_json import encode_value
from mission_control.domain.engine.unit_wire import UnitRef, UnitStart
from mission_control.domain.surface.edge_types import JsonValue, TenantId


class PostgresCoveredCalls:
    def __init__(self, pool: LoginPool) -> None:
        self.pool = pool

    async def memory_enabled(self, unit: UnitRef) -> bool:
        return cast(
            bool,
            await functions.run_memory_enabled(
                self.pool, Scope(TenantId(unit.tenant), unit.application), unit.run_id
            ),
        )

    async def start(self, parent: UnitStart, seal: ChildSeal) -> UUID:
        unit = parent.unit
        child = await functions.start_covered_call(
            self.pool,
            Scope(TenantId(unit.tenant), unit.application),
            unit.run_id,
            unit.address,
            unit.attempt,
            parent.plan_hash,
            parent.configuration_hash,
            seal.run_id,
            uuid5(seal.run_id, "launch-decision"),
            uuid5(seal.run_id, "launch-audit"),
            seal.document,
            seal.plan,
            seal.hashes.per_run_hash,
            seal.hashes.hash,
            cast(JsonValue, encode_value(seal.inputs)),
        )
        return UUID(str(child))

    async def cancel(self, unit: UnitRef) -> UUID | None:
        child = await functions.cancel_covered_call(
            self.pool,
            Scope(TenantId(unit.tenant), unit.application),
            unit.run_id,
            unit.address,
            unit.attempt,
        )
        return UUID(str(child)) if child else None
