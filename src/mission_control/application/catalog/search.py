"""The catalog's search, the same through every surface: orient, find and describe.

Specification 21 with the owner's design of 2026-12-09. `orient` says what can be searched and
how; `find` is the one search, narrowed by family, kind and facets; `describe` opens one row and
pages the rows under it. Each call reads one scoped snapshot and names it by its stamp.
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from hashlib import sha256
from typing import Any, Literal

from mission_control.application.catalog.catalog_surface import (
    Child,
    Collapsed,
    Component,
    DescribeReply,
    DescribeRequest,
    FacetValue,
    FindReply,
    FindRequest,
    KindGuide,
    KindTotal,
    Match,
    OrientReply,
    OrientRequest,
)
from mission_control.application.catalog.items import CatalogDefect, to_catalog_item
from mission_control.application.ports.catalog_port import CatalogPort, CatalogRefused
from mission_control.domain.catalog.catalog_items import ItemRefused
from mission_control.domain.catalog.component_discovery import (
    discoverable,
    normalize,
    search_docs,
)
from mission_control.domain.catalog.component_discovery import (
    stamp as catalog_stamp,
)
from mission_control.domain.catalog.workflow_outline import FORMS, PATTERNS, PLACEMENTS
from mission_control.domain.search.provider_table import ProviderTable
from mission_control.domain.surface.edge_types import CallContext, PrincipalId, TenantId
from mission_control.release import RELEASE


# What a row of each kind is, what narrows it, one example call and how to open it. The families
# and kinds a caller sees come from the index; this only explains them.
@dataclass(frozen=True)
class KindGuideText:
    """Explain one searchable kind and how to narrow or open it."""

    what_it_is: str
    narrowed_by: tuple[str, ...]
    example_call: str
    how_to_open: str


# Stop after three scoped snapshots without a successful index write.
INDEX_RETRIES = 3
# Bound the displayed title and summary independently of the query length.
MATCH_LINE_CHARS = 300
# Cap the number of distinct search terms sent to the index.
MAX_QUERY_TERMS = 32

KIND_GUIDES: dict[str, KindGuideText] = {
    "skill": KindGuideText(
        "a skill: its SKILL.md and the files beside it",
        ("collection",),
        'find query="company funding" kinds=["skill"]',
        "describe the ref: SKILL.md, then its files and examples as children",
    ),
    "file": KindGuideText(
        "one file of a skill",
        ("collection",),
        'find query="script" kinds=["file"]',
        "describe the ref: the file's text",
    ),
    "mcp_server": KindGuideText(
        "an MCP server: its transport and the tools it serves",
        ("provider",),
        'find query="web search" kinds=["mcp_server"]',
        "describe the ref: its tools as children",
    ),
    "tool": KindGuideText(
        "one tool of an MCP server; enabled says whether the pin's allowlist has it",
        ("mcp_server",),
        'find query="crawl a site" families=["tool"]',
        "describe the ref: its description and parameters",
    ),
    "provider": KindGuideText(
        "an agent provider: its features and capabilities",
        (),
        'find query="deep agents" kinds=["provider"]',
        "describe the ref: features and capabilities as children",
    ),
    "feature": KindGuideText(
        "a provider feature or middleware a harness profile can switch on",
        ("provider",),
        'find query="todo list" kinds=["feature"]',
        "describe the ref: its settings",
    ),
    "capability": KindGuideText(
        "what a provider keeps at its pinned version: level, stability and proof",
        ("provider",),
        'find query="return files" families=["capability"]',
        "describe the ref: its level, limit and proof",
    ),
    "workflow": KindGuideText(
        "a published workflow, a worked example of the manifest language: inputs, exports, the "
        "stage-graph patterns it uses (see patterns) and its sealed manifest",
        ("uses",),
        'find query="join all fan-in" families=["workflow"]',
        "describe the ref: the outline then the whole manifest; stages and examples as children",
    ),
    "stage": KindGuideText(
        "one stage of a published workflow: its activation (after, join, when, routes, on_fail), "
        "input bindings (from, collect, placement), output contracts and kind's fields",
        (),
        'find query="map over" kinds=["stage"]',
        "describe the ref: the stage's exact syntax as JSON",
    ),
    "operator": KindGuideText(
        "a built-in operator for an `operator` stage: deterministic compute over rows, no model "
        "turn (validate, dedupe, concat, count_support, vote, top_k, ...)",
        ("uses",),
        'find query="deduplicate rows" kinds=["operator"]',
        "describe the ref: its input, params and result schemas",
    ),
    "schema": KindGuideText(
        "a JSON schema an output, an input or an operator names; every object closes with "
        "additionalProperties: false",
        ("uses",),
        'find query="finding row" kinds=["schema"]',
        "describe the ref: the schema document",
    ),
    "contract_profile": KindGuideText(
        "an output contract to name with `profile:`: its form, schema and checks",
        ("uses",),
        'find query="report" kinds=["contract_profile"]',
        "describe the ref: the fields it sets",
    ),
    "example": KindGuideText(
        "an example: a workflow's launchable sample inputs or a skill's example file",
        ("collection",),
        'find query="research" families=["example"]',
        "describe the ref: the example in full",
    ),
}
DEFAULT_GUIDE = KindGuideText(
    "a catalog component",
    ("provider", "uses"),
    'find query="..." kinds=["<kind>"]',
    "describe the ref: its document",
)


def facet_values(rows: Any) -> tuple[FacetValue, ...]:
    """Return each facet value with its visible count."""
    return tuple(FacetValue(str(row["value"]), int(row["count"])) for row in rows)


def _check_find_limits(request: FindRequest) -> None:
    if not 1 <= request.limit <= 10 or len(request.query) > 300:
        raise ItemRefused(
            "ITEM_INVALID",
            "limit",
            {
                "explain": "find takes a limit from 1 to 10 and a query of at most 300 "
                "characters; "
                "follow `next` for more."
            },
        )
    if request.after is not None and request.stamp is None:
        raise ItemRefused("ITEM_INVALID", "after")


def _grouping(request: FindRequest) -> str:
    # Group by item only for an open search. A family or kind, or a filter that selects rows
    # inside one item (a server's tools, a provider's features and capabilities), asks for
    # those rows themselves: grouping would fold them into their one parent.
    narrowed = (
        request.families is not None
        or request.kinds is not None
        or request.mcp_server is not None
        or request.provider is not None
    )
    return request.group or ("none" if narrowed else "item")


def _cursor_prefix(request: FindRequest, group: str, stamp: str | None) -> str:
    asked = [
        stamp,
        request.query,
        request.families,
        request.kinds,
        request.collection,
        request.provider,
        request.mcp_server,
        request.uses,
        group,
    ]
    return json.dumps(asked, ensure_ascii=False)[:-1] + ", "


def _search_query(request: FindRequest, group: str) -> dict[str, object]:
    normal = normalize(request.query)
    return {
        "normal": normal,
        "terms": sorted(set(normal.split()))[:MAX_QUERY_TERMS],
        "fold": request.query.casefold(),
        "browse": not request.query.strip(),
        "families": list(request.families) if request.families is not None else None,
        "kinds": list(request.kinds) if request.kinds is not None else None,
        "collection": request.collection,
        "provider": request.provider,
        "server": request.mcp_server,
        "uses": request.uses,
        "group": group,
        "limit": request.limit,
        "after": request.after,
        "prefix": _cursor_prefix(request, group, request.stamp),
    }


def _check_stamp(requested: str | None, stamp: str) -> None:
    if requested is not None and stamp != requested:
        raise CatalogRefused("CATALOG_STAMP_CHANGED", None, {"pointer": "/stamp"})


def _matches(rows: Any) -> tuple[Match, ...]:
    return tuple(
        Match(
            ref=hit["ref"],
            family=hit["family"],
            kind=hit["kind"],
            line=(f"{hit['title']} — {hit['summary']}" if hit["summary"] else hit["title"])[
                :MATCH_LINE_CHARS
            ],
            basis=hit["basis"],
            hash=hit["hash"],
            definitions_hash=hit["definitions_hash"],
            item=hit["item"],
            parent=hit["parent"],
            hits=int(hit["hits"]),
            collection=hit["collection"],
        )
        for hit in rows
    )


def _next_cursor(
    request: FindRequest, group: str, stamp: str, page: Any, matches: tuple[Match, ...]
) -> str | None:
    if page["start"] + len(matches) < page["total"]:
        encoded = (
            _cursor_prefix(request, group, stamp)
            + json.dumps(matches[-1].ref, ensure_ascii=False)
            + "]"
        )
        return sha256(encoded.encode()).hexdigest()
    return None


def _check_describe_limits(request: DescribeRequest) -> None:
    if not 0 <= request.offset <= 2147483646 or not 0 <= request.children_offset <= 100000:
        raise ItemRefused("ITEM_INVALID", "after")


class CatalogSearch:
    """Orient, find and describe components in a tenant-scoped catalog snapshot.

    CatalogHandlers uses these reads on every surface. CatalogPort serves the page
    and records missing search rows. A cursor only applies at its original stamp.
    Spec: 21.
    """

    def __init__(
        self, port: CatalogPort, provider_table: ProviderTable | None, provider_version: str
    ) -> None:
        self.port = port
        self.provider_table = provider_table
        self.provider_version = provider_version

    async def read_search_page(
        self,
        tenant: TenantId,
        viewer: PrincipalId,
        mode: Literal["orient", "find", "describe"],
        request: Mapping[str, object],
    ) -> Mapping[str, object]:
        """One search read; a visible item without index rows is indexed, then asked again."""
        missed = 0
        while True:
            page = await self.port.navigate(tenant, viewer, mode, request)
            missing = page.get("missing")
            if not isinstance(missing, list):
                return page
            read = await self.port.read(tenant, viewer, missing)
            indexed = False
            for stored in read.items.values():
                row = to_catalog_item(stored)
                if not discoverable(row):
                    continue
                pin = (row.tool_definitions or {}).get("hash")
                if pin != stored.definitions_hash:
                    raise CatalogDefect("stored tool definitions differ from their pin", row.ref)
                written = await self.port.index_search(
                    tenant,
                    viewer,
                    row.ref,
                    row.hash,
                    stored.definitions_hash,
                    search_docs(row, self.provider_table),
                )
                indexed = indexed or written
            # Revocation or a concurrent publisher can move a pin after it was read. Each
            # retry asks PostgreSQL for a new scoped snapshot; an unchanged ref can have a new pin.
            missed = 0 if indexed else missed + 1
            if missed >= INDEX_RETRIES:
                raise CatalogRefused("CATALOG_STAMP_CHANGED", None, {"pointer": "/stamp"})

    async def _read_page_and_stamp(
        self, call: CallContext, mode: Literal["orient", "find", "describe"], **query: object
    ) -> tuple[str, Any]:
        # The contract returns a JSON page whose fields depend on the search mode.
        viewer = call.catalog_principal
        page = await self.read_search_page(call.tenant, viewer, mode, query)
        stamp = catalog_stamp(
            str(call.tenant),
            str(call.actor_chain[-1].principal),
            str(viewer),
            RELEASE,
            self.provider_version,
            str(page["generation"]),
        )
        return stamp, page["reply"]

    async def orient(self, call: CallContext, request: OrientRequest) -> OrientReply:
        """Describe the kinds, facets and forms visible to this caller."""
        stamp, page = await self._read_page_and_stamp(call, "orient")
        guides = []
        for row in page["kinds"]:
            guide = KIND_GUIDES.get(row["kind"], DEFAULT_GUIDE)
            guides.append(
                KindGuide(
                    family=row["family"],
                    kind=row["kind"],
                    count=int(row["count"]),
                    result=guide.what_it_is,
                    filters=guide.narrowed_by,
                    example=guide.example_call,
                    drill=guide.how_to_open,
                )
            )
        return OrientReply(
            caller=str(call.actor_chain[-1].principal),
            stamp=stamp,
            counts=tuple(guides),
            collections=facet_values(page["collections"]),
            providers=facet_values(page["providers"]),
            servers=facet_values(page["servers"]),
            release=RELEASE,
            provider_table=self.provider_version,
            patterns=PATTERNS,
            placements=PLACEMENTS,
            forms=FORMS,
        )

    async def find(self, call: CallContext, request: FindRequest) -> FindReply:
        """Search visible components, returning a bounded page at the requested stamp."""
        _check_find_limits(request)
        group = _grouping(request)
        stamp, page = await self._read_page_and_stamp(call, "find", **_search_query(request, group))
        _check_stamp(request.stamp, stamp)
        if page["start"] is None:
            raise ItemRefused("ITEM_INVALID", "after")
        matches = _matches(page["rows"])
        next_cursor = _next_cursor(request, group, stamp, page, matches)
        return FindReply(
            stamp=stamp,
            results=matches,
            total=int(page["total"]),
            counts=tuple(
                KindTotal(r["family"], r["kind"], int(r["count"])) for r in page["counts"]
            ),
            collapsed=tuple(Collapsed(r["collection"], int(r["more"])) for r in page["collapsed"]),
            next=next_cursor,
        )

    async def describe(self, call: CallContext, request: DescribeRequest) -> DescribeReply:
        """Open one component and its children at the caller's catalog stamp."""
        _check_describe_limits(request)
        stamp, page = await self._read_page_and_stamp(
            call,
            "describe",
            ref=request.ref,
            offset=request.offset,
            children_offset=request.children_offset,
        )
        if page is None:
            raise CatalogRefused("ITEM_NOT_FOUND", None, {"ref": request.ref})
        if request.stamp != stamp:
            raise CatalogRefused("CATALOG_STAMP_CHANGED", None, {"pointer": "/stamp"})
        if request.offset > page["length"]:
            raise ItemRefused("ITEM_INVALID", "after")
        return DescribeReply(
            stamp=stamp,
            component=Component(**page["doc"]),
            body=page["body"],
            omitted=page["length"] - request.offset - len(page["body"]),
            children=tuple(Child(**c) for c in page["children"]),
            children_total=int(page["children_total"]),
        )
