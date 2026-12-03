"""Read run and unit projections from the tenant-scoped contract (05, section 7.11)."""

from dataclasses import asdict
from uuid import UUID

from pydantic import TypeAdapter

from mission_control.adapters.postgres.scope import LoginPool, Scope
from mission_control.adapters.postgres.wrappers import reads
from mission_control.application.engine.run_reads import (
    ListUnitsReply,
    ListUnitsRequest,
    ShowRunReply,
    UnitLine,
)
from mission_control.application.launch.launch_rows import LaunchScope
from mission_control.domain.engine.scheduler.state import UnitStatus


class PostgresRunReads:
    def __init__(self, pool: LoginPool) -> None:
        self.pool = pool

    async def show_run(self, scope: LaunchScope, run_id: UUID) -> ShowRunReply | None:
        return await self.run_overview(scope, run_id)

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
        page = units[: request.limit]
        return ListUnitsReply(
            request.run_id, page, page[-1].address if len(units) > request.limit else None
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
