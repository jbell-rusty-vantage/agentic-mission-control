"""Read the provider routes used to check lifecycle hook attachments."""

from collections.abc import Mapping, Sequence

from mission_control.domain.engine.compiler.compile_types import TenantId
from mission_control.domain.search.provider_table import ProviderTable


class HookRoutes:
    def __init__(self, table: ProviderTable) -> None:
        self.table = table

    async def read(self, tenant: TenantId, keys: Sequence[str]) -> Mapping[str, object]:
        routes: dict[str, object] = {}
        for key in keys:
            provider, _, name = key.partition("/")
            row = self.table.row(provider)
            cell = row.cells.get(name) if row else None
            routes[key] = cell.route if cell else None
        return routes
