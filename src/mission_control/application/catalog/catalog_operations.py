"""Surface entries and handlers for the catalog's six operations."""

from collections.abc import Callable
from dataclasses import asdict

from mission_control.application.catalog.catalog import Catalog
from mission_control.application.catalog.catalog_types import (
    PAGE_SIZES as PAGE_SIZES,
)
from mission_control.application.catalog.catalog_types import (
    REPLY_BUDGETS as REPLY_BUDGETS,
)
from mission_control.application.catalog.catalog_types import (
    ApproveDefinitionsReply,
    ApproveDefinitionsRequest,
    ItemRefRequest,
    ItemStateReply,
    ListItemsReply,
    ListItemsRequest,
    PutItemReply,
    PutItemRequest,
    ShowItemReply,
    ShowItemRequest,
)
from mission_control.application.catalog.navigation import (
    DescribeReply,
    DescribeRequest,
    FindReply,
    FindRequest,
    Navigation,
    OrientReply,
    OrientRequest,
)
from mission_control.application.edge.edge_codes import fingerprint
from mission_control.application.ports.catalog_port import CatalogRefused
from mission_control.domain.catalog.catalog_codes import CATALOG_CODES, WHAT
from mission_control.domain.catalog.catalog_items import ItemRefused
from mission_control.domain.engine.compiler.findings import Refusal, Remedy
from mission_control.domain.engine.compiler.manifest_types import JsonPointer
from mission_control.domain.search.provider_checks import PROVIDER_CODES
from mission_control.domain.surface.edge_types import CallContext, Handler, OperationEntry, Surface

FEATURES = ("mc.agent-configuration", "mc.catalog-selection")
SURFACES: frozenset[Surface] = frozenset({"api", "mcp", "cli"})
_CODES = {entry.code: entry for entry in (*CATALOG_CODES, *PROVIDER_CODES)}


def catalog_entries(handler: Handler) -> tuple[OperationEntry, ...]:
    return _entries(lambda name: handler)


def _entries(handler_for: Callable[[str], Handler]) -> tuple[OperationEntry, ...]:
    discovery = (
        (
            "orient",
            OrientRequest,
            OrientReply,
            "Identify the caller and count visible, runnable components.",
        ),
        (
            "find",
            FindRequest,
            FindReply,
            "Search visible components by ref, title, provider or purpose.",
        ),
        (
            "describe",
            DescribeRequest,
            DescribeReply,
            "Inspect a component and its immutable pin at a visible catalog stamp.",
        ),
    )
    return (
        *(
            OperationEntry(
                name,
                "read",
                frozenset({"person", "agent"}),
                False,
                FEATURES,
                "Catalog",
                request,
                reply,
                description,
                "find_and_author",
                SURFACES,
                None,
                handler_for(name),
            )
            for name, request, reply, description in discovery
        ),
        OperationEntry(
            "put_item",
            "act",
            frozenset({"person", "agent"}),
            False,
            FEATURES,
            "Catalog",
            PutItemRequest,
            PutItemReply,
            "Put one version of a catalog item from an item file. A version that exists is "
            "never changed.",
            "find_and_author",
            SURFACES,
            "document",
            handler_for("put_item"),
        ),
        OperationEntry(
            "retire_item",
            "act",
            frozenset({"person"}),
            True,
            FEATURES,
            "Catalog",
            ItemRefRequest,
            ItemStateReply,
            "Retire one version of a catalog item. New drafts can no longer name it.",
            "find_and_author",
            SURFACES,
            None,
            handler_for("retire_item"),
        ),
        OperationEntry(
            "revoke_item",
            "act",
            frozenset({"person"}),
            True,
            FEATURES,
            "Catalog",
            ItemRefRequest,
            ItemStateReply,
            "Mark one version of a catalog item as revoked. No draft can be checked with it and no "
            "run sealed with it from then on.",
            "find_and_author",
            SURFACES,
            None,
            handler_for("revoke_item"),
        ),
        OperationEntry(
            "approve_definitions",
            "act",
            frozenset({"person"}),
            True,
            FEATURES,
            "Catalog",
            ApproveDefinitionsRequest,
            ApproveDefinitionsReply,
            "Pin what a remote MCP server serves now as its approved tool definitions.",
            "find_and_author",
            SURFACES,
            None,
            handler_for("approve_definitions"),
        ),
        OperationEntry(
            "show_item",
            "read",
            frozenset({"person", "agent", "run"}),
            False,
            FEATURES,
            "Catalog",
            ShowItemRequest,
            ShowItemReply,
            "Show one catalog item: its state, its hash and its body, within a budget of "
            "characters.",
            "find_and_author",
            SURFACES,
            None,
            handler_for("show_item"),
        ),
        OperationEntry(
            "list_items",
            "read",
            frozenset({"person", "agent", "run"}),
            False,
            FEATURES,
            "Catalog",
            ListItemsRequest,
            ListItemsReply,
            "List catalog items by kind and state, one line for each version, in pages.",
            "find_and_author",
            SURFACES,
            None,
            handler_for("list_items"),
        ),
    )


def _refusal(error: ItemRefused | CatalogRefused) -> Refusal:
    entry = _CODES[error.code]
    assert entry.kind is not None and entry.retry_safe is not None
    detail = dict(error.detail)
    detail["reason"] = error.reason
    pointer = str(detail.get("pointer", ""))
    reason = error.reason if entry.reasons else None
    text = WHAT.get(error.code, entry.meaning)
    explain = detail.pop("explain", None)  # a field's own allowed values, when the code is general
    return Refusal(
        error.code,
        reason,
        JsonPointer(pointer),
        text.format_map(detail) + (f" {explain}" if explain else ""),
        entry.meaning.format_map(detail),
        entry.retry_safe,
        Remedy(entry.what_to_change),
        f"refusal:{error.code}",
        entry.kind,
        fingerprint(error.code, reason, pointer, None),
    )


def catalog_operations(catalog: Catalog, provider_version: str = "") -> tuple[OperationEntry, ...]:
    async def put(call: CallContext, request: PutItemRequest) -> PutItemReply:
        row = await catalog.put_item(call, request.document)
        return PutItemReply(**asdict(row))

    async def retire(call: CallContext, request: ItemRefRequest) -> ItemStateReply:
        row = await catalog.retire_item(call, request.ref)
        return ItemStateReply(**asdict(row))

    async def revoke(call: CallContext, request: ItemRefRequest) -> ItemStateReply:
        row = await catalog.revoke_item(call, request.ref)
        return ItemStateReply(**asdict(row))

    async def approve(
        call: CallContext, request: ApproveDefinitionsRequest
    ) -> ApproveDefinitionsReply:
        row = await catalog.approve_definitions(call, request.ref)
        return ApproveDefinitionsReply(**asdict(row))

    async def show(call: CallContext, request: ShowItemRequest) -> ShowItemReply:
        return await catalog.show_item(call, request.ref, request.budget)

    async def list_items(call: CallContext, request: ListItemsRequest) -> ListItemsReply:
        return await catalog.list_items(
            call, request.kind, request.state, request.after, request.limit
        )

    navigation = Navigation(catalog, provider_version)
    handlers: dict[str, Handler] = {
        "orient": navigation.orient,
        "find": navigation.find,
        "describe": navigation.describe,
        "put_item": put,
        "retire_item": retire,
        "revoke_item": revoke,
        "approve_definitions": approve,
        "show_item": show,
        "list_items": list_items,
    }
    return _entries(lambda name: _guarded(handlers[name]))


def _guarded(handler: Handler) -> Handler:
    async def handle(call: CallContext, request: object) -> object:
        try:
            return await handler(call, request)
        except (CatalogRefused, ItemRefused) as error:
            return _refusal(error)

    return handle
