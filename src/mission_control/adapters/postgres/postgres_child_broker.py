"""Tenant-bound calls to the durable child allocator and exchange ledger."""

from typing import Any, cast

from mission_control.adapters.postgres.scope import LoginPool, Scope
from mission_control.adapters.postgres.wrappers import functions
from mission_control.application.engine.child_broker import ChildExchange
from mission_control.domain.engine.unit_wire import UnitRef
from mission_control.domain.surface.edge_types import TenantId


class PostgresChildBroker:
    def __init__(self, pool: LoginPool) -> None:
        self.pool = pool

    async def apply(
        self,
        unit: UnitRef,
        session: int,
        actor: str,
        call: str,
        digest: str,
        verb: str,
        name: str,
        fields: dict[str, Any],
    ) -> Any:
        return await functions.apply_child_invocation(
            self.pool,
            Scope(TenantId(unit.tenant), unit.application),
            unit.run_id,
            unit.address,
            unit.attempt,
            session,
            actor,
            call,
            digest,
            verb,
            name,
            fields,
        )

    async def rotate(
        self, exchange: ChildExchange, generation: int, summary: str
    ) -> dict[str, Any]:
        unit = exchange.unit
        value = await functions.rotate_child_window(
            self.pool,
            Scope(TenantId(unit.tenant), unit.application),
            unit.run_id,
            unit.address,
            unit.attempt,
            exchange.session,
            exchange.name,
            exchange.number,
            generation,
            summary,
        )

        return cast(dict[str, Any], value)

    async def load(self, exchange: ChildExchange) -> dict[str, Any] | None:
        unit = exchange.unit
        value = await functions.read_child_exchange(
            self.pool,
            Scope(TenantId(unit.tenant), unit.application),
            unit.run_id,
            unit.address,
            unit.attempt,
            exchange.session,
            exchange.name,
            exchange.number,
        )
        return cast(dict[str, Any] | None, value)
