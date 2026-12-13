"""Bind catalog operations to their services.

Materialization binds each method by its operation spec name. Each method delegates to ItemStore,
CatalogSearch, CatalogImport or ProviderCatalog, and the domain's error converter handles refusals
outside the methods.
"""

from dataclasses import asdict

from mission_control.application.catalog.catalog_errors import CATALOG_ERROR_TYPES, catalog_refusal
from mission_control.application.catalog.catalog_surface import (
    SPECS,
    AdmitReply,
    ApproveDefinitionsReply,
    ApproveDefinitionsRequest,
    DescribeReply,
    DescribeRequest,
    FindReply,
    FindRequest,
    ImportReply,
    ImportRequest,
    ItemRefRequest,
    ItemStateReply,
    ListItemsReply,
    ListItemsRequest,
    OrientReply,
    OrientRequest,
    ProviderShowReply,
    ProviderShowRequest,
    ProvidersReply,
    ProvidersRequest,
    PutItemReply,
    PutItemRequest,
    ShowItemReply,
    ShowItemRequest,
)
from mission_control.application.catalog.importing import CatalogImport
from mission_control.application.catalog.items import ItemStore
from mission_control.application.catalog.providers import ProviderCatalog
from mission_control.application.catalog.search import CatalogSearch
from mission_control.domain.surface.edge_types import CallContext
from mission_control.domain.surface.operation_spec import Domain


class CatalogHandlers:
    """Serve catalog requests by calling their corresponding service methods.

    Used by: the operation dispatcher through materialize.
    Calls: ItemStore, CatalogSearch, CatalogImport and ProviderCatalog.
    """

    def __init__(
        self,
        items: ItemStore,
        search: CatalogSearch,
        imports: CatalogImport,
        providers: ProviderCatalog,
    ) -> None:
        self.items = items
        self.search = search
        self.imports = imports
        self.providers = providers

    async def catalog_orient(self, call: CallContext, request: OrientRequest) -> OrientReply:
        """Identify the caller's catalog view. See CatalogSearch.orient."""
        return await self.search.orient(call, request)

    async def catalog_find(self, call: CallContext, request: FindRequest) -> FindReply:
        """Search visible catalog components. See CatalogSearch.find."""
        return await self.search.find(call, request)

    async def catalog_describe(self, call: CallContext, request: DescribeRequest) -> DescribeReply:
        """Read one component at its catalog stamp. See CatalogSearch.describe."""
        return await self.search.describe(call, request)

    async def catalog_show(self, call: CallContext, request: ShowItemRequest) -> ShowItemReply:
        """Show one catalog item version. See ItemStore.show."""
        return await self.items.show(call, request.ref, request.budget)

    async def catalog_list(self, call: CallContext, request: ListItemsRequest) -> ListItemsReply:
        """List item versions in a page. See ItemStore.list_versions."""
        return await self.items.list_versions(
            call, request.kind, request.state, request.after, request.limit
        )

    async def catalog_put(self, call: CallContext, request: PutItemRequest) -> PutItemReply:
        """Put an item version from a document. See ItemStore.put."""
        result = await self.items.put(call, request.document)
        return PutItemReply(**asdict(result))

    async def catalog_import(self, call: CallContext, request: ImportRequest) -> ImportReply:
        """Copy a configured source's skills into the catalog. See CatalogImport.import_source."""
        return await self.imports.import_source(call, request)

    async def catalog_retire(self, call: CallContext, request: ItemRefRequest) -> ItemStateReply:
        """Retire one exact version of a catalog item. See ItemStore.retire."""
        result = await self.items.retire(call, request.ref)
        return ItemStateReply(**asdict(result))

    async def catalog_revoke(self, call: CallContext, request: ItemRefRequest) -> ItemStateReply:
        """Revoke one exact version of a catalog item. See ItemStore.revoke."""
        result = await self.items.revoke(call, request.ref)
        return ItemStateReply(**asdict(result))

    async def catalog_approve_tools(
        self, call: CallContext, request: ApproveDefinitionsRequest
    ) -> ApproveDefinitionsReply:
        """Pin an MCP server's tool definitions. See ItemStore.approve_tools."""
        result = await self.items.approve_tools(call, request.ref)
        return ApproveDefinitionsReply(**asdict(result))

    async def catalog_admit(self, call: CallContext, request: ItemRefRequest) -> AdmitReply:
        """Admit one exact version an agent put or imported. See ItemStore.admit."""
        result = await self.items.admit(call, request.ref)
        return AdmitReply(**asdict(result))

    async def catalog_providers(
        self, call: CallContext, request: ProvidersRequest
    ) -> ProvidersReply:
        """List the providers of the loaded table. See ProviderCatalog.list_providers."""
        return self.providers.list_providers(request)

    async def catalog_provider_show(
        self, call: CallContext, request: ProviderShowRequest
    ) -> ProviderShowReply:
        """Show one provider's capabilities. See ProviderCatalog.show."""
        return self.providers.show(request)


DOMAIN = Domain(
    name="catalog",
    title="Catalog: components and capabilities",
    question="What parts and capabilities exist, and what can each provider do?",
    specs=SPECS,
    handlers=CatalogHandlers,
    error_types=CATALOG_ERROR_TYPES,
    to_refusal=catalog_refusal,
    services={
        "catalog_orient": "mission_control.application.catalog.search:CatalogSearch.orient",
        "catalog_find": "mission_control.application.catalog.search:CatalogSearch.find",
        "catalog_describe": "mission_control.application.catalog.search:CatalogSearch.describe",
        "catalog_show": "mission_control.application.catalog.items:ItemStore.show",
        "catalog_list": "mission_control.application.catalog.items:ItemStore.list_versions",
        "catalog_put": "mission_control.application.catalog.items:ItemStore.put",
        "catalog_import": (
            "mission_control.application.catalog.importing:CatalogImport.import_source"
        ),
        "catalog_retire": "mission_control.application.catalog.items:ItemStore.retire",
        "catalog_revoke": "mission_control.application.catalog.items:ItemStore.revoke",
        "catalog_approve_tools": (
            "mission_control.application.catalog.items:ItemStore.approve_tools"
        ),
        "catalog_admit": "mission_control.application.catalog.items:ItemStore.admit",
        "catalog_providers": (
            "mission_control.application.catalog.providers:ProviderCatalog.list_providers"
        ),
        "catalog_provider_show": (
            "mission_control.application.catalog.providers:ProviderCatalog.show"
        ),
    },
    merged={},
)
