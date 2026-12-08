"""Return the tenant's non-secret publication pins during check and submit."""

from collections.abc import Mapping, Sequence

from mission_control.adapters.local.export_routes import ExportRoutes
from mission_control.domain.engine.compiler.compile_types import TenantId


class PublicationLookup:
    def __init__(self, routes: ExportRoutes, application: str):
        self.routes = routes
        self.application = application

    async def read(self, tenant: TenantId, keys: Sequence[str]) -> Mapping[str, object]:
        result = {}
        for key in keys:
            pin = self.routes.pin(tenant, self.application, key)
            effect = self.routes.effect(tenant, self.application, key)
            if pin and effect:
                result[key] = {"pin": pin, "effect": effect}
        return result
