"""Bind catalog operations to their services.

Materialization binds each method by its operation spec name. Each method delegates to Catalog
or Navigation, and the domain's error converter handles refusals outside the methods.
"""

from dataclasses import asdict

from mission_control.application.catalog.catalog import Catalog
from mission_control.application.catalog.catalog_errors import CATALOG_ERROR_TYPES, catalog_refusal
from mission_control.application.catalog.catalog_surface import (
    SPECS,
    ApproveDefinitionsReply,
    ApproveDefinitionsRequest,
    DescribeReply,
    DescribeRequest,
    FindReply,
    FindRequest,
    ItemRefRequest,
    ItemStateReply,
    ListItemsReply,
    ListItemsRequest,
    OrientReply,
    OrientRequest,
    PutItemReply,
    PutItemRequest,
    ShowItemReply,
    ShowItemRequest,
)
from mission_control.application.catalog.navigation import Navigation
from mission_control.domain.surface.edge_types import CallContext
from mission_control.domain.surface.operation_spec import Domain


class CatalogHandlers:
    """Serve catalog requests by calling their corresponding service methods.

    Used by: the operation dispatcher through materialize.
    Calls: Catalog and Navigation.
    """

    def __init__(self, catalog: Catalog, navigation: Navigation) -> None:
        self.catalog = catalog
        self.navigation = navigation

    async def catalog_orient(self, call: CallContext, request: OrientRequest) -> OrientReply:
        """Identify the caller's catalog view. See Navigation.orient."""
        return await self.navigation.orient(call, request)

    async def catalog_find(self, call: CallContext, request: FindRequest) -> FindReply:
        """Search visible catalog components. See Navigation.find."""
        return await self.navigation.find(call, request)

    async def catalog_describe(self, call: CallContext, request: DescribeRequest) -> DescribeReply:
        """Read one component at its catalog stamp. See Navigation.describe."""
        return await self.navigation.describe(call, request)

    async def catalog_show(self, call: CallContext, request: ShowItemRequest) -> ShowItemReply:
        """Show one catalog item version. See Catalog.show_item."""
        return await self.catalog.show_item(call, request.ref, request.budget)

    async def catalog_list(self, call: CallContext, request: ListItemsRequest) -> ListItemsReply:
        """List item versions in a page. See Catalog.list_items."""
        return await self.catalog.list_items(
            call, request.kind, request.state, request.after, request.limit
        )

    async def catalog_put(self, call: CallContext, request: PutItemRequest) -> PutItemReply:
        """Put an item version from a document. See Catalog.put_item."""
        result = await self.catalog.put_item(call, request.document)
        return PutItemReply(**asdict(result))

    async def catalog_retire(self, call: CallContext, request: ItemRefRequest) -> ItemStateReply:
        """Retire one exact version of a catalog item. See Catalog.retire_item."""
        result = await self.catalog.retire_item(call, request.ref)
        return ItemStateReply(**asdict(result))

    async def catalog_revoke(self, call: CallContext, request: ItemRefRequest) -> ItemStateReply:
        """Revoke one exact version of a catalog item. See Catalog.revoke_item."""
        result = await self.catalog.revoke_item(call, request.ref)
        return ItemStateReply(**asdict(result))

    async def catalog_approve_tools(
        self, call: CallContext, request: ApproveDefinitionsRequest
    ) -> ApproveDefinitionsReply:
        """Pin an MCP server's tool definitions. See Catalog.approve_definitions."""
        result = await self.catalog.approve_definitions(call, request.ref)
        return ApproveDefinitionsReply(**asdict(result))


DOMAIN = Domain(
    name="catalog",
    title="Catalog: components and capabilities",
    question="What parts and capabilities exist, and what can each provider do?",
    specs=SPECS,
    handlers=CatalogHandlers,
    error_types=CATALOG_ERROR_TYPES,
    to_refusal=catalog_refusal,
    services={
        "catalog_orient": "mission_control.application.catalog.navigation:Navigation.orient",
        "catalog_find": "mission_control.application.catalog.navigation:Navigation.find",
        "catalog_describe": "mission_control.application.catalog.navigation:Navigation.describe",
        "catalog_show": "mission_control.application.catalog.catalog:Catalog.show_item",
        "catalog_list": "mission_control.application.catalog.catalog:Catalog.list_items",
        "catalog_put": "mission_control.application.catalog.catalog:Catalog.put_item",
        "catalog_retire": "mission_control.application.catalog.catalog:Catalog.retire_item",
        "catalog_revoke": "mission_control.application.catalog.catalog:Catalog.revoke_item",
        "catalog_approve_tools": (
            "mission_control.application.catalog.catalog:Catalog.approve_definitions"
        ),
    },
    merged={},
    notes=(
        "U19 adds catalog_providers and catalog_provider_show.",
        "U20 adds catalog_import and catalog_admit.",
    ),
)
