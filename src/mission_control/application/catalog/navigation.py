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

from mission_control.application.catalog.catalog import Catalog
from mission_control.application.ports.catalog_port import CatalogRefused
from mission_control.domain.catalog.catalog_items import ItemRefused
from mission_control.domain.catalog.component_discovery import normalize, stamp
from mission_control.domain.catalog.workflow_outline import FORMS, PATTERNS, PLACEMENTS
from mission_control.domain.surface.edge_types import CallContext, JsonValue
from mission_control.release import RELEASE

Family = Literal["component", "tool", "capability", "workflow", "example"]
Group = Literal["none", "item"]

# What a row of each kind is, what narrows it, one example call and how to open it. The families
# and kinds a caller sees come from the index; this only explains them.
_GUIDE: dict[str, tuple[str, tuple[str, ...], str, str]] = {
    "skill": (
        "a skill: its SKILL.md and the files beside it",
        ("collection",),
        'find query="company funding" kinds=["skill"]',
        "describe the ref: SKILL.md, then its files and examples as children",
    ),
    "file": (
        "one file of a skill",
        ("collection",),
        'find query="script" kinds=["file"]',
        "describe the ref: the file's text",
    ),
    "mcp_server": (
        "an MCP server: its transport and the tools it serves",
        ("provider",),
        'find query="web search" kinds=["mcp_server"]',
        "describe the ref: its tools as children",
    ),
    "tool": (
        "one tool of an MCP server; enabled says whether the pin's allowlist has it",
        ("mcp_server",),
        'find query="crawl a site" families=["tool"]',
        "describe the ref: its description and parameters",
    ),
    "provider": (
        "an agent provider: its features and capabilities",
        (),
        'find query="deep agents" kinds=["provider"]',
        "describe the ref: features and capabilities as children",
    ),
    "feature": (
        "a provider feature or middleware a harness profile can switch on",
        ("provider",),
        'find query="todo list" kinds=["feature"]',
        "describe the ref: its settings",
    ),
    "capability": (
        "what a provider keeps at its pinned version: level, stability and proof",
        ("provider",),
        'find query="return files" families=["capability"]',
        "describe the ref: its level, limit and proof",
    ),
    "workflow": (
        "a published workflow, a worked example of the manifest language: inputs, exports, the "
        "stage-graph patterns it uses (see patterns) and its sealed manifest",
        ("uses",),
        'find query="join all fan-in" families=["workflow"]',
        "describe the ref: the outline then the whole manifest; stages and examples as children",
    ),
    "stage": (
        "one stage of a published workflow: its activation (after, join, when, routes, on_fail), "
        "input bindings (from, collect, placement), output contracts and kind's fields",
        (),
        'find query="map over" kinds=["stage"]',
        "describe the ref: the stage's exact syntax as JSON",
    ),
    "operator": (
        "a built-in operator for an `operator` stage: deterministic compute over rows, no model "
        "turn (validate, dedupe, concat, count_support, vote, top_k, ...)",
        ("uses",),
        'find query="deduplicate rows" kinds=["operator"]',
        "describe the ref: its input, params and result schemas",
    ),
    "schema": (
        "a JSON schema an output, an input or an operator names; every object closes with "
        "additionalProperties: false",
        ("uses",),
        'find query="finding row" kinds=["schema"]',
        "describe the ref: the schema document",
    ),
    "contract_profile": (
        "an output contract to name with `profile:`: its form, schema and checks",
        ("uses",),
        'find query="report" kinds=["contract_profile"]',
        "describe the ref: the fields it sets",
    ),
    "example": (
        "an example: a workflow's launchable sample inputs or a skill's example file",
        ("collection",),
        'find query="research" families=["example"]',
        "describe the ref: the example in full",
    ),
}
_DEFAULT_GUIDE = (
    "a catalog component",
    ("provider", "uses"),
    'find query="..." kinds=["<kind>"]',
    "describe the ref: its document",
)


@dataclass(frozen=True)
class OrientRequest:
    pass


@dataclass(frozen=True)
class KindGuide:
    family: str
    kind: str
    count: int
    result: str
    filters: tuple[str, ...]
    example: str
    drill: str


@dataclass(frozen=True)
class FacetValue:
    value: str
    count: int


@dataclass(frozen=True)
class OrientReply:
    caller: str
    stamp: str
    counts: tuple[KindGuide, ...]
    collections: tuple[FacetValue, ...]
    providers: tuple[FacetValue, ...]
    servers: tuple[FacetValue, ...]
    release: str
    provider_table: str
    # The stage-graph pattern words a workflow or stage row can carry, by group: search with
    # them (`find query="loop until" families=["workflow"]`).
    patterns: Mapping[str, tuple[str, ...]]
    # How an agent stage receives each input placement and submits each output form.
    placements: Mapping[str, str]
    forms: Mapping[str, str]


@dataclass(frozen=True)
class FindRequest:
    query: str = ""
    families: tuple[Family, ...] | None = None
    kinds: tuple[str, ...] | None = None
    collection: str | None = None
    provider: str | None = None
    mcp_server: str | None = None
    uses: str | None = None
    group: Group | None = None
    limit: int = 10
    after: str | None = None
    stamp: str | None = None


@dataclass(frozen=True)
class Match:
    ref: str
    family: str
    kind: str
    line: str
    basis: str
    hash: str
    definitions_hash: str | None
    item: str
    parent: str | None
    hits: int
    collection: str | None


@dataclass(frozen=True)
class KindTotal:
    family: str
    kind: str
    count: int


@dataclass(frozen=True)
class Collapsed:
    collection: str
    more: int


@dataclass(frozen=True)
class FindReply:
    stamp: str
    results: tuple[Match, ...]
    total: int
    counts: tuple[KindTotal, ...]
    collapsed: tuple[Collapsed, ...]
    next: str | None


@dataclass(frozen=True)
class DescribeRequest:
    ref: str
    stamp: str
    offset: int = 0
    children_offset: int = 0


@dataclass(frozen=True)
class Component:
    ref: str
    item: str
    parent: str | None
    family: str
    kind: str
    title: str
    summary: str
    hash: str
    definitions_hash: str | None
    facets: Mapping[str, JsonValue]


@dataclass(frozen=True)
class Child:
    ref: str
    family: str
    kind: str
    title: str
    summary: str


@dataclass(frozen=True)
class DescribeReply:
    stamp: str
    component: Component
    body: str
    omitted: int
    children: tuple[Child, ...]
    children_total: int


def _values(rows: Any) -> tuple[FacetValue, ...]:
    return tuple(FacetValue(str(r["value"]), int(r["count"])) for r in rows)


class Navigation:
    def __init__(self, catalog: Catalog, provider_version: str):
        self.catalog = catalog
        self.provider_version = provider_version

    async def _page(
        self, call: CallContext, mode: Literal["orient", "find", "describe"], **query: object
    ) -> tuple[str, Any]:
        principal = call.catalog_principal
        page = await self.catalog.navigate(call.tenant, principal, mode, query)
        identity = stamp(
            str(call.tenant),
            str(call.actor_chain[-1].principal),
            str(principal),
            RELEASE,
            self.provider_version,
            str(page["generation"]),
        )
        return identity, page["reply"]

    async def orient(self, call: CallContext, request: OrientRequest) -> OrientReply:
        identity, page = await self._page(call, "orient")
        guides = []
        for row in page["kinds"]:
            result, filters, example, drill = _GUIDE.get(row["kind"], _DEFAULT_GUIDE)
            guides.append(
                KindGuide(
                    row["family"], row["kind"], int(row["count"]), result, filters, example, drill
                )
            )
        return OrientReply(
            str(call.actor_chain[-1].principal),
            identity,
            tuple(guides),
            _values(page["collections"]),
            _values(page["providers"]),
            _values(page["servers"]),
            RELEASE,
            self.provider_version,
            PATTERNS,
            PLACEMENTS,
            FORMS,
        )

    async def find(self, call: CallContext, request: FindRequest) -> FindReply:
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
        # Group by item only for an open search. A family or kind, or a filter that selects rows
        # inside one item (a server's tools, a provider's features and capabilities), asks for
        # those rows themselves: grouping would fold them into their one parent.
        narrowed = (
            request.families is not None
            or request.kinds is not None
            or request.mcp_server is not None
            or request.provider is not None
        )
        group = request.group or ("none" if narrowed else "item")

        def prefix(identity: str | None) -> str:
            asked = [
                identity,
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

        normal = normalize(request.query)
        identity, page = await self._page(
            call,
            "find",
            normal=normal,
            terms=sorted(set(normal.split()))[:32],
            fold=request.query.casefold(),
            browse=not request.query.strip(),
            families=list(request.families) if request.families is not None else None,
            kinds=list(request.kinds) if request.kinds is not None else None,
            collection=request.collection,
            provider=request.provider,
            server=request.mcp_server,
            uses=request.uses,
            group=group,
            limit=request.limit,
            after=request.after,
            prefix=prefix(request.stamp),
        )
        if request.stamp is not None and identity != request.stamp:
            raise CatalogRefused("CATALOG_STAMP_CHANGED", None, {"pointer": "/stamp"})
        if page["start"] is None:
            raise ItemRefused("ITEM_INVALID", "after")
        matches = tuple(
            Match(
                hit["ref"],
                hit["family"],
                hit["kind"],
                (f"{hit['title']} — {hit['summary']}" if hit["summary"] else hit["title"])[:300],
                hit["basis"],
                hit["hash"],
                hit["definitions_hash"],
                hit["item"],
                hit["parent"],
                int(hit["hits"]),
                hit["collection"],
            )
            for hit in page["rows"]
        )
        after = None
        if page["start"] + len(matches) < page["total"]:
            encoded = prefix(identity) + json.dumps(matches[-1].ref, ensure_ascii=False) + "]"
            after = sha256(encoded.encode()).hexdigest()
        return FindReply(
            identity,
            matches,
            int(page["total"]),
            tuple(KindTotal(r["family"], r["kind"], int(r["count"])) for r in page["counts"]),
            tuple(Collapsed(r["collection"], int(r["more"])) for r in page["collapsed"]),
            after,
        )

    async def describe(self, call: CallContext, request: DescribeRequest) -> DescribeReply:
        if not 0 <= request.offset <= 2147483646 or not 0 <= request.children_offset <= 100000:
            raise ItemRefused("ITEM_INVALID", "after")
        identity, page = await self._page(
            call,
            "describe",
            ref=request.ref,
            offset=request.offset,
            children_offset=request.children_offset,
        )
        if page is None:
            raise CatalogRefused("ITEM_NOT_FOUND", None, {"ref": request.ref})
        if request.stamp != identity:
            raise CatalogRefused("CATALOG_STAMP_CHANGED", None, {"pointer": "/stamp"})
        if request.offset > page["length"]:
            raise ItemRefused("ITEM_INVALID", "after")
        return DescribeReply(
            identity,
            Component(**page["doc"]),
            page["body"],
            page["length"] - request.offset - len(page["body"]),
            tuple(Child(**c) for c in page["children"]),
            int(page["children_total"]),
        )
