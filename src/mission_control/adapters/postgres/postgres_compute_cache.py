"""Read and commit fenced operator results through the generated contract wrappers."""

from typing import Any
from uuid import UUID

from mission_control.adapters.postgres.scope import LoginPool, Scope
from mission_control.adapters.postgres.wrappers import functions
from mission_control.domain.engine.canonical_json import Hash
from mission_control.domain.engine.unit_wire import UnitRef
from mission_control.domain.surface.edge_types import TenantId


class PostgresComputeCache:
    def __init__(self, pool: LoginPool) -> None:
        self.pool = pool

    async def claim(
        self,
        unit: UnitRef,
        key: Hash,
        pin: Hash,
        inputs: list[Hash],
        params: Hash,
        holder: UUID,
        script: bool,
    ) -> dict[str, Any]:
        result = await functions.claim_operator_result(
            self.pool,
            Scope(TenantId(unit.tenant), unit.application),
            unit.run_id,
            unit.address,
            unit.attempt,
            key,
            pin,
            inputs,
            params,
            holder,
            script,
        )
        if not isinstance(result, dict):
            raise RuntimeError("Invalid compute claim reply")
        return result

    async def finish(
        self,
        unit: UnitRef,
        key: Hash,
        holder: UUID,
        digest: Hash | None,
        failure: dict[str, Any] | None,
    ) -> bool:
        return bool(
            await functions.finish_operator_result(
                self.pool,
                Scope(TenantId(unit.tenant), unit.application),
                unit.run_id,
                unit.address,
                unit.attempt,
                key,
                holder,
                digest,
                failure,
            )
        )
