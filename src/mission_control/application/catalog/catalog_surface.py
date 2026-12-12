"""Catalog operation contracts, examples and reply renderers.

The catalog describes the components and capabilities available to an agent or workflow.
An item is an immutable version addressed by a ref such as `skill:tavily-research@1`.
Putting a different body requires a new version; retirement and revocation change its state.

Discover with catalog_orient, catalog_find, catalog_describe, catalog_show and catalog_list.
Author with catalog_put. Govern versions with catalog_retire, catalog_revoke and
catalog_approve_tools. U19 adds provider list and detail reads. U20 adds import and admission.
Materialization reads these specs, and the handlers and services use their request and reply types.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from mission_control.domain.catalog.catalog_items import EXACT_REF_PATTERN, ITEM_KINDS
from mission_control.domain.surface.constraints import GivenWith, Length, OneOf, Pattern, Range
from mission_control.domain.surface.edge_types import JsonValue, PrincipalKind, Surface
from mission_control.domain.surface.operation_spec import (
    Example,
    OperationSpec,
    Paging,
    Rendered,
    Repeat,
    TodayFacts,
)

# Fixed budgets keep item bodies within the caller's chosen reply size.
REPLY_BUDGETS = (2_000, 8_000, 32_000)
# Fixed page sizes bound list replies while letting callers choose how much to browse.
PAGE_SIZES = (10, 25, 100)
FEATURES = ("mc.catalog-selection", "mc.agent-configuration")
EVERYWHERE: frozenset[Surface] = frozenset({"api", "cli", "mcp"})
PEOPLE_AND_AGENTS: frozenset[PrincipalKind] = frozenset({"person", "agent"})
ITEM = ("catalog_item", "ref")
# Search may load catalog items and refresh the index before reading it.
LAZY_INDEX = ("functions.read_catalog_items", "functions.index_catalog_search")

# The limits the catalog's specs declare (U14). The edge refuses a value outside them.
# An exact version: the catalog's own grammar, so the edge and the catalog cannot disagree.
EXACT_REF = Pattern(
    EXACT_REF_PATTERN.removeprefix("^").removesuffix("$"),
    "an exact ref `kind:item@version` (not `@latest`)",
)
# One page of find results fits an agent's reply; `next` reads the rest.
FIND_PAGE_MOST = 10
# Search words past this many characters only slow the index; no ref or title is longer.
FIND_QUERY_CHARS = 300
# describe pages its body by character offset; one below the Postgres integer ceiling, so
# offset + 1 is still an integer.
DESCRIBE_OFFSET_MOST = 2**31 - 2
# describe pages its children by count; the most rows one item can hold under it.
DESCRIBE_CHILDREN_MOST = 100_000
# A shown ref: a kind, an item of MAX_ITEM_ID (128) and a version of MAX_VERSION (64), with room.
SHOW_REF_CHARS = 260
# A described ref is a search row's ref: an item's ref and a child's path under it (a tool, a file,
# a stage); the search index holds up to 600 characters (tables/catalog_search_doc.sql).
DESCRIBE_REF_CHARS = 600
# The lifecycle states a version can be in, and so the states a list can select.
ITEM_STATES = ("active", "retired", "revoked")

# Keep orient and describe previews short when the catalog holds many rows or long documents.
_KIND_PREVIEW = 12
_FACET_PREVIEW = 8
_SUMMARY_PREVIEW = 200
_BODY_PREVIEW = 600
_BODY_LINES = 12
_CHILD_PREVIEW = 8


Family = Literal["component", "tool", "capability", "workflow", "example"]
Group = Literal["none", "item"]


@dataclass(frozen=True)
class PutItemRequest:
    """An item file containing a versioned reference and its body."""

    document: bytes


@dataclass(frozen=True)
class PutItemReply:
    """The stored version, its hash and whether the put created it."""

    ref: str
    hash: str
    generation: str
    created: bool


@dataclass(frozen=True)
class ItemRefRequest:
    """The exact reference of the version to retire or revoke."""

    ref: str


@dataclass(frozen=True)
class ItemStateReply:
    """The version's resulting state and whether the action changed it."""

    ref: str
    state: str
    generation: str
    changed: bool


@dataclass(frozen=True)
class ApproveDefinitionsRequest:
    """The exact MCP server reference whose tools to approve."""

    ref: str


@dataclass(frozen=True)
class ApproveDefinitionsReply:
    """The pinned tool definitions hash and whether it changed."""

    ref: str
    definitions_hash: str
    generation: str
    changed: bool


@dataclass(frozen=True)
class ShowItemRequest:
    """A version to show and the character budget for its body."""

    ref: str
    budget: int = 8000


@dataclass(frozen=True)
class ShowItemReply:
    """A version's state, flags, hashes, tools and budgeted body."""

    ref: str
    exact: str
    hash: str
    state: str
    admitted: bool
    runnable: bool
    granted: bool
    generation: str
    definitions_hash: str | None
    tools: tuple[str, ...]

    tools_omitted: int
    body: str
    characters: int
    omitted: int


@dataclass(frozen=True)
class ListItemsRequest:
    """The item version filters and the page to read."""

    kind: str | None = None
    state: str | None = None
    after: str | None = None
    limit: int = 25


@dataclass(frozen=True)
class ItemLine:
    """One version in a list, with its state and availability flags."""

    ref: str
    state: str
    admitted: bool
    runnable: bool
    newest: bool


@dataclass(frozen=True)
class ListItemsReply:
    """A page of item versions and the cursor for the next page."""

    lines: tuple[ItemLine, ...]
    returned: int
    more: bool
    next: str | None


@dataclass(frozen=True)
class OrientRequest:
    """A request to identify the caller's view of the catalog."""


@dataclass(frozen=True)
class KindGuide:
    """A searchable kind, its row count and how to use it."""

    family: str
    kind: str
    count: int
    result: str
    filters: tuple[str, ...]
    example: str
    drill: str


@dataclass(frozen=True)
class FacetValue:
    """One filter value and the number of rows that have it."""

    value: str
    count: int


@dataclass(frozen=True)
class OrientReply:
    """The caller's catalog view and the available search filters."""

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
    """Search terms, optional filters and a continuation for one catalog stamp."""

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
    """A matching catalog row and why it matched the search."""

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
    """The count of matching rows for one family and kind."""

    family: str
    kind: str
    count: int


@dataclass(frozen=True)
class Collapsed:
    """The number of additional matches collapsed under a collection."""

    collection: str
    more: int


@dataclass(frozen=True)
class FindReply:
    """A page of search results with counts and a continuation."""

    stamp: str
    results: tuple[Match, ...]
    total: int
    counts: tuple[KindTotal, ...]
    collapsed: tuple[Collapsed, ...]
    next: str | None


@dataclass(frozen=True)
class DescribeRequest:
    """A catalog row to describe with separate body and child offsets."""

    ref: str
    stamp: str
    offset: int = 0
    children_offset: int = 0


@dataclass(frozen=True)
class Component:
    """The identity, immutable pin and summary of a catalog row."""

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
    """A child row and its title, ready to open by reference."""

    ref: str
    family: str
    kind: str
    title: str
    summary: str


@dataclass(frozen=True)
class DescribeReply:
    """A catalog row with a slice of its body and children."""

    stamp: str
    component: Component
    body: str
    omitted: int
    children: tuple[Child, ...]
    children_total: int


def render_orient(reply: OrientReply) -> Rendered:
    """Summarize the catalog view and show how to start searching.

    Args:
        reply: The caller's catalog view and available filters.

    Returns:
        The text and suggested next calls for display.
    """
    lines = tuple(
        f"{guide.kind:<18} {guide.count:>4}  {guide.result}"
        for guide in reply.counts[:_KIND_PREVIEW]
    )
    if len(reply.counts) > _KIND_PREVIEW:
        lines += (f"(+{len(reply.counts) - _KIND_PREVIEW} more kinds)",)
    for label, values in (
        ("collections", reply.collections),
        ("providers", reply.providers),
        ("mcp servers", reply.servers),
    ):
        if values:
            lines += (
                f"{label}: "
                + ", ".join(f"{value.value} {value.count}" for value in values[:_FACET_PREVIEW]),
            )
    total = sum(guide.count for guide in reply.counts)
    return Rendered(
        f"You can search {total} rows of {len(reply.counts)} kinds (stamp {reply.stamp})",
        lines,
        ('catalog_find query="<words>"', "catalog_providers"),
    )


def render_find(reply: FindReply) -> Rendered:
    """Show the matches, their counts and how to continue the search.

    Args:
        reply: The current page of matching components.

    Returns:
        The text and suggested next calls for display.
    """
    kinds = ", ".join(f"{kind_total.kind} {kind_total.count}" for kind_total in reply.counts)
    lines = tuple(f"{match.ref:<38} {match.line}" for match in reply.results)
    if kinds:
        lines += (f"by kind: {kinds}",)
    for collapsed in reply.collapsed:
        lines += (f"(+{collapsed.more} more in collection {collapsed.collection})",)
    next_calls: tuple[str, ...] = (f"catalog_describe ref=<one ref above> stamp={reply.stamp}",)
    if reply.next:
        next_calls += (f"catalog_find <same query> after={reply.next} stamp={reply.stamp}",)
    return Rendered(
        f"{reply.total} component(s) match; showing {len(reply.results)}", lines, next_calls
    )


def render_describe(reply: DescribeReply) -> Rendered:
    """Preview a component's pinned text and child rows.

    Args:
        reply: The component and its current body and child slices.

    Returns:
        The text and suggested next calls for display.
    """
    component = reply.component
    lines: tuple[str, ...] = (
        f"{component.family} / {component.kind} · hash {component.hash}",
        component.summary[:_SUMMARY_PREVIEW],
    )
    body = reply.body[:_BODY_PREVIEW]
    if len(reply.body) > _BODY_PREVIEW:
        body += " …"
    lines += tuple(body.splitlines()[:_BODY_LINES])
    if reply.omitted:
        lines += (f"({reply.omitted} more characters of the body)",)
    lines += tuple(f"child {child.ref}  {child.title}" for child in reply.children[:_CHILD_PREVIEW])
    if reply.children_total > len(reply.children):
        lines += (f"({reply.children_total - len(reply.children)} more children)",)
    next_calls: tuple[str, ...] = ()
    if reply.omitted:
        next_calls += (
            f"catalog_describe ref={component.ref} stamp={reply.stamp} offset={len(reply.body)}",
        )
    if reply.children:
        next_calls += (f"catalog_describe ref={reply.children[0].ref} stamp={reply.stamp}",)
    return Rendered(f"{component.ref} — {component.title}", lines, next_calls)


def render_show(reply: ShowItemReply) -> Rendered:
    """Show a version's state, availability, hash and body size.

    Args:
        reply: The item version and its budgeted body.

    Returns:
        The text and suggested next calls for display.
    """
    flags = " ".join(
        f"{name}={'yes' if value else 'no'}"
        for name, value in (
            ("admitted", reply.admitted),
            ("runnable", reply.runnable),
            ("granted", reply.granted),
        )
    )
    lines: tuple[str, ...] = (flags, f"hash {reply.hash}")
    if reply.tools:
        more = f" (+{reply.tools_omitted} more)" if reply.tools_omitted else ""
        lines += (f"tools: {', '.join(reply.tools)}{more}",)
    lines += (f"body: {reply.characters - reply.omitted} of {reply.characters} characters shown",)
    next_calls: tuple[str, ...] = (
        (f"catalog_show ref={reply.exact} budget={REPLY_BUDGETS[-1]}",) if reply.omitted else ()
    )
    return Rendered(f"{reply.exact} — {reply.state}", lines, next_calls)


def render_list(reply: ListItemsReply) -> Rendered:
    """Show a page of version states and how to open an item.

    Args:
        reply: The current page of item version lines.

    Returns:
        The text and suggested next calls for display.
    """
    lines = tuple(
        f"{line.ref:<44} {line.state:<8}"
        f"{' newest' if line.newest else ''}{'' if line.admitted else ' NOT ADMITTED'}"
        f"{'' if line.runnable else ' not runnable'}"
        for line in reply.lines
    )
    next_calls: tuple[str, ...] = (
        (f"catalog_list <same filters> after={reply.next}",) if reply.next else ()
    )
    return Rendered(
        f"{reply.returned} item version(s)" + (", more follow" if reply.more else ""),
        lines,
        (*next_calls, "catalog_show ref=<one ref above>"),
    )


def render_put(reply: PutItemReply) -> Rendered:
    """Report whether the put created a version.

    Args:
        reply: The stored item and its creation status.

    Returns:
        The text and suggested next calls for display.
    """
    headline = (
        f"Put {reply.ref}"
        if reply.created
        else f"{reply.ref} already exists with this exact content"
    )
    return Rendered(
        headline,
        (f"hash {reply.hash}", f"catalog generation {reply.generation}"),
        (f"catalog_show ref={reply.ref}",),
    )


def render_state(reply: ItemStateReply) -> Rendered:
    """Report the outcome of retiring or revoking a version.

    Args:
        reply: The resulting item state and change status.

    Returns:
        The text and suggested next calls for display.
    """
    headline = (
        f"{reply.ref} is now {reply.state}"
        if reply.changed
        else f"{reply.ref} was already {reply.state}"
    )
    return Rendered(
        headline, (f"catalog generation {reply.generation}",), ("catalog_list state=active",)
    )


def render_approved_tools(reply: ApproveDefinitionsReply) -> Rendered:
    """Report the pinned tool definitions and whether they changed.

    Args:
        reply: The resulting pin and change status.

    Returns:
        The text and suggested next calls for display.
    """
    headline = (
        f"Pinned the tools {reply.ref} serves now"
        if reply.changed
        else f"{reply.ref} already pins exactly these tools"
    )
    return Rendered(
        headline,
        (f"definitions {reply.definitions_hash}", f"catalog generation {reply.generation}"),
        (f"catalog_show ref={reply.ref}",),
    )


def _today_facts(summary: str) -> TodayFacts:
    return TodayFacts(owner="Catalog", group="find_and_author", summary=summary)


CATALOG_ORIENT = OperationSpec(
    name="catalog_orient",
    title="Orient: what can be searched",
    today="orient",
    today_facts=_today_facts("Identify the caller and count visible, runnable components."),
    mode="read",
    request=OrientRequest,
    reply=OrientReply,
    callers=PEOPLE_AND_AGENTS,
    surfaces=EVERYWHERE,
    summary="Say who you are to the catalog and count the components you can see, by kind.",
    use_when="First call of a session. It names the kinds, filters and stamp to search with.",
    effect="reads",
    refuses=("ITEM_INVALID", "CATALOG_STAMP_CHANGED"),
    render=render_orient,
    stores=("functions.catalog_orient", "functions.tenant_application", *LAZY_INDEX),
    features=FEATURES,
    examples=(
        Example(
            "See what the catalog holds",
            {},
            reply=OrientReply(
                caller="5f0e…",
                stamp="c1f0e2",
                counts=(
                    KindGuide(
                        family="component",
                        kind="skill",
                        count=14,
                        result="a skill: its SKILL.md and the files beside it",
                        filters=("collection",),
                        example='find query="company funding" kinds=["skill"]',
                        drill="describe the ref: SKILL.md, then its files and examples as children",
                    ),
                    KindGuide(
                        family="component",
                        kind="mcp_server",
                        count=3,
                        result="an MCP server: its transport and the tools it serves",
                        filters=("provider",),
                        example='find query="web search" kinds=["mcp_server"]',
                        drill="describe the ref: its tools as children",
                    ),
                ),
                collections=(
                    FacetValue(value="knowledge-services", count=11),
                    FacetValue(value="tavily", count=3),
                ),
                providers=(FacetValue(value="provider:deep_agents", count=106),),
                servers=(FacetValue(value="mcp_server:tavily", count=4),),
                release="dev",
                provider_table="sha256:9d2c…",
                patterns={},
                placements={},
                forms={},
            ),
        ),
    ),
)

CATALOG_FIND = OperationSpec(
    name="catalog_find",
    title="Find components",
    today="find",
    today_facts=_today_facts("Search visible components by ref, title, provider or purpose."),
    mode="read",
    request=FindRequest,
    reply=FindReply,
    callers=PEOPLE_AND_AGENTS,
    surfaces=EVERYWHERE,
    summary="Search visible components by text, kind, provider, MCP server or what they use.",
    use_when="You know roughly what you need; use catalog_describe once you have a ref.",
    field_notes={
        "query": "Words to match against refs, titles and purposes; empty browses everything.",
        "families": "Narrow to component, tool, capability, workflow or example.",
        "kinds": "Narrow to item kinds, e.g. skill, mcp_server, agent_profile, hook.",
        "collection": "Narrow to one source collection, e.g. tavily or knowledge-services.",
        "provider": "Only rows of this provider, e.g. provider:deep_agents.",
        "mcp_server": "Only tools served by this MCP server ref.",
        "uses": "Only items that use this ref.",
        "group": "item: one row per item (default for an open search); none: every matching row.",
        "limit": "Results per page, 1 to 10; follow `next` for more.",
        "after": "The previous reply's `next`, to read the next page; given only with `stamp`.",
        "stamp": "The previous reply's `stamp`; required with `after`, so pages stay consistent.",
    },
    constraints={
        "limit": (Range(1, FIND_PAGE_MOST),),
        "query": (Length(0, FIND_QUERY_CHARS),),
        "after": (GivenWith("stamp"),),
    },
    effect="reads",
    bounded_by=("limit",),
    paging=Paging(
        "page",
        "request `limit` (1-10), `after` (opaque) and `stamp`; reply `next`, "
        "`total`; the cursor is only valid at one stamp",
    ),
    refuses=("ITEM_INVALID", "CATALOG_STAMP_CHANGED"),
    render=render_find,
    stores=("functions.catalog_find", "functions.tenant_application", *LAZY_INDEX),
    features=FEATURES,
    examples=(
        Example(
            "Find web-research skills",
            {"query": "web research", "kinds": ["skill"], "limit": 3},
            reply=FindReply(
                stamp="c1f0e2",
                results=(
                    Match(
                        ref="skill:tavily-research@1",
                        family="component",
                        kind="skill",
                        line="Tavily research — multi-step web research with citations",
                        basis="title",
                        hash="sha256:4be1…",
                        definitions_hash=None,
                        item="tavily-research",
                        parent=None,
                        hits=3,
                        collection="tavily",
                    ),
                    Match(
                        ref="skill:knowledge-research@1.1.0",
                        family="component",
                        kind="skill",
                        line="knowledge-research — retrieval with evidence units",
                        basis="summary",
                        hash="sha256:51cc…",
                        definitions_hash=None,
                        item="knowledge-research",
                        parent=None,
                        hits=1,
                        collection="knowledge-services",
                    ),
                ),
                total=7,
                counts=(KindTotal(family="component", kind="skill", count=7),),
                collapsed=(Collapsed(collection="firecrawl", more=3),),
                next="7f3a…",
            ),
        ),
        Example(
            "A page size above the limit is refused at the edge",
            {"query": "web research", "limit": 50},
            expect="REQUEST_INVALID",
            offline=True,
        ),
        Example(
            "A cursor without its stamp is refused at the edge",
            {"query": "web research", "after": "7f3a"},
            expect="REQUEST_INVALID",
            offline=True,
        ),
    ),
)

CATALOG_DESCRIBE = OperationSpec(
    name="catalog_describe",
    title="Describe one component",
    today="describe",
    today_facts=_today_facts(
        "Inspect a component and its immutable pin at a visible catalog stamp."
    ),
    mode="read",
    request=DescribeRequest,
    reply=DescribeReply,
    callers=PEOPLE_AND_AGENTS,
    surfaces=EVERYWHERE,
    summary="Open one search row: its text, its exact pin, and the rows under it, in pages.",
    use_when="After catalog_find, to read a skill, a server's tools or a workflow's stages.",
    field_notes={
        "ref": "A ref from catalog_find or from a `children` list.",
        "stamp": "The stamp of the reply the ref came from.",
        "offset": "Where in the body to start, in characters; use the last reply's body length.",
        "children_offset": "How many children to skip.",
    },
    constraints={
        "offset": (Range(0, DESCRIBE_OFFSET_MOST),),
        "children_offset": (Range(0, DESCRIBE_CHILDREN_MOST),),
        "ref": (Length(1, DESCRIBE_REF_CHARS),),
    },
    effect="reads",
    bounded_by=("offset", "children_offset"),
    paging=Paging(
        "slice",
        "request `offset` and `children_offset` (numbers); reply `omitted` "
        "(characters left) and `children_total`; no `next` field",
    ),
    refuses=("ITEM_INVALID", "ITEM_NOT_FOUND", "CATALOG_STAMP_CHANGED"),
    render=render_describe,
    resource=ITEM,
    stores=("functions.catalog_describe", "functions.tenant_application", *LAZY_INDEX),
    features=FEATURES,
    examples=(
        Example(
            "Read a skill",
            {"ref": "skill:knowledge-research@1.1.0", "stamp": "c1f0e2"},
            reply=DescribeReply(
                stamp="c1f0e2",
                component=Component(
                    ref="skill:knowledge-research@1.1.0",
                    item="knowledge-research",
                    parent=None,
                    family="component",
                    kind="skill",
                    title="knowledge-research",
                    summary="Research a question with cited evidence.",
                    hash="sha256:51cc…",
                    definitions_hash=None,
                    facets={"collection": "knowledge-services"},
                ),
                body="# Knowledge research\n\nUse when a question needs sources you can cite. …",
                omitted=8870,
                children=(
                    Child(
                        ref="skill:knowledge-research@1.1.0#file/references/method.md",
                        family="component",
                        kind="file",
                        title="references/method.md",
                        summary="How to plan a research pass",
                    ),
                ),
                children_total=11,
            ),
        ),
    ),
)

CATALOG_SHOW = OperationSpec(
    name="catalog_show",
    title="Show one item version",
    today="show_item",
    today_facts=_today_facts(
        "Show one catalog item: its state, its hash and its body, within a budget of characters."
    ),
    mode="read",
    request=ShowItemRequest,
    reply=ShowItemReply,
    callers=frozenset({"person", "agent", "run"}),
    surfaces=EVERYWHERE,
    summary="Show one catalog item: its state, flags, hash, tool names and body within a budget.",
    use_when="You have a ref and need its stored state (admitted, runnable) or its exact document.",
    field_notes={
        "ref": "`kind:item@version`, or `kind:item@latest` for the newest admitted version.",
        "budget": "At most this many characters of the body.",
    },
    constraints={
        "budget": (OneOf(REPLY_BUDGETS),),
        "ref": (Length(1, SHOW_REF_CHARS),),
    },
    effect="reads",
    bounded_by=("budget",),
    paging=Paging(
        "budget",
        "request `budget` (2000, 8000 or 32000 characters); reply "
        "`characters` (whole size) and `omitted`",
    ),
    refuses=("ITEM_INVALID", "ITEM_NOT_FOUND"),
    render=render_show,
    resource=ITEM,
    stores=("functions.read_catalog_items", "functions.tenant_application"),
    features=FEATURES,
    examples=(
        Example(
            "Show the Tavily MCP server",
            {"ref": "mcp_server:tavily@2", "budget": 2000},
            reply=ShowItemReply(
                ref="mcp_server:tavily@2",
                exact="mcp_server:tavily@2",
                hash="sha256:0d4e…",
                state="active",
                admitted=True,
                runnable=True,
                granted=True,
                generation="c1f0e2",
                definitions_hash="sha256:77ab…",
                tools=("tavily_crawl", "tavily_extract", "tavily_map", "tavily_search"),
                tools_omitted=0,
                body='{"body":{"url":"https://mcp.tavily.com/mcp", …}',
                characters=5120,
                omitted=3120,
            ),
        ),
        Example(
            "A budget that is not one of the three is refused at the edge",
            {"ref": "mcp_server:tavily@2", "budget": 5000},
            expect="REQUEST_INVALID",
            offline=True,
        ),
    ),
)

CATALOG_LIST = OperationSpec(
    name="catalog_list",
    title="List item versions",
    today="list_items",
    today_facts=_today_facts(
        "List catalog items by kind and state, one line for each version, in pages."
    ),
    mode="read",
    request=ListItemsRequest,
    reply=ListItemsReply,
    callers=frozenset({"person", "agent", "run"}),
    surfaces=EVERYWHERE,
    summary="List catalog items by kind and state, one line for each version, in pages.",
    use_when="Read every version of a kind, including retired and unadmitted versions.",
    field_notes={
        "kind": "Only this item kind, e.g. skill.",
        "state": "Only versions in this state.",
        "after": "The previous reply's `next` (the last ref of that page).",
        "limit": "Lines per page.",
    },
    constraints={
        "kind": (OneOf(ITEM_KINDS),),
        "state": (OneOf(ITEM_STATES),),
        "limit": (OneOf(PAGE_SIZES),),
        "after": (EXACT_REF,),
    },
    effect="reads",
    bounded_by=("limit",),
    paging=Paging(
        "page",
        "request `limit` (10, 25 or 100) and `after` (a ref); reply `returned`, "
        "`more`, `next`: already the standard's three facts, as loose fields",
    ),
    refuses=("ITEM_INVALID",),
    render=render_list,
    stores=("reads.list_catalog_items", "functions.tenant_application"),
    features=FEATURES,
    examples=(
        Example(
            "List active skills",
            {"kind": "skill", "state": "active", "limit": 10},
            reply=ListItemsReply(
                lines=(
                    ItemLine(
                        ref="skill:knowledge-research@1.1.0",
                        state="active",
                        admitted=False,
                        runnable=True,
                        newest=True,
                    ),
                    ItemLine(
                        ref="skill:tavily-research@1",
                        state="active",
                        admitted=True,
                        runnable=True,
                        newest=True,
                    ),
                ),
                returned=2,
                more=False,
                next=None,
            ),
        ),
    ),
)

CATALOG_PUT = OperationSpec(
    name="catalog_put",
    title="Put a component version",
    today="put_item",
    today_facts=_today_facts(
        "Put one version of a catalog item from an item file. A version that exists is "
        "never changed."
    ),
    mode="act",
    request=PutItemRequest,
    reply=PutItemReply,
    document_field="document",
    callers=PEOPLE_AND_AGENTS,
    surfaces=EVERYWHERE,
    summary="Put a catalog item version from an item file. An existing version never changes.",
    use_when="Adding a component or its next version. Only a version a person put can run.",
    field_notes={"document": "The item file (YAML or JSON): `ref: kind:item@version` and `body:`."},
    effect="external",  # an mcp_server item is probed at its URL for its tool definitions
    refuses=(
        "ITEM_INVALID",
        "ITEM_BODY_INVALID",
        "KIND_NOT_AUTHORED",
        "ITEM_VERSION_EXISTS",
        "ITEM_NOT_FOUND",
        "REMOTE_SERVER_UNREADABLE",
        "SCRIPTED_MODEL_REFUSED",
    ),
    render=render_put,
    resource=("catalog_item", "document"),
    stores=(
        "functions.catalog_item_granted",
        "functions.put_catalog_item",
        "internal.write_audit_row",
        "internal.bump_catalog_generation",
        "functions.tenant_application",
    ),
    services=("remote_mcp",),
    repeat=Repeat(
        "content",
        "The same reply with `created: false`. The same ref with different "
        "content is refused ITEM_VERSION_EXISTS; nothing is overwritten.",
    ),
    features=FEATURES,
    examples=(
        Example(
            "Put a hook",
            {"document": "ref: hook:report-written@1\nbody: {…}"},
            reply=PutItemReply(
                ref="hook:report-written@1", hash="sha256:e19c…", generation="c1f0e3", created=True
            ),
        ),
    ),
)


_GOVERN_NOTE = {"ref": "The exact version: `kind:item@version`."}

CATALOG_RETIRE = OperationSpec(
    name="catalog_retire",
    title="Retire a component version",
    today="retire_item",
    today_facts=_today_facts(
        "Retire one version of a catalog item. New drafts can no longer name it."
    ),
    mode="act",
    request=ItemRefRequest,
    reply=ItemStateReply,
    callers=frozenset({"person"}),
    person_only=True,
    surfaces=EVERYWHERE,
    summary="Retire one version of a catalog item. New drafts can no longer name it.",
    field_notes=_GOVERN_NOTE,
    constraints={
        "ref": (EXACT_REF,),
    },
    effect="destructive",
    refuses=("ITEM_INVALID", "ITEM_NOT_FOUND", "ITEM_ACT_REFUSED", "ITEM_STATE_REFUSED"),
    render=render_state,
    resource=ITEM,
    stores=(
        "functions.read_catalog_items",
        "functions.set_catalog_item_state",
        "internal.write_audit_row",
    ),
    repeat=Repeat("state", "The same reply with `changed: false`."),
    features=FEATURES,
    examples=(
        Example(
            "Retire an old profile",
            {"ref": "agent_profile:deep-research@1"},
            reply=ItemStateReply(
                ref="agent_profile:deep-research@1",
                state="retired",
                generation="c1f0e4",
                changed=True,
            ),
        ),
    ),
)

CATALOG_REVOKE = OperationSpec(
    name="catalog_revoke",
    title="Revoke a component version",
    today="revoke_item",
    today_facts=_today_facts(
        "Mark one version of a catalog item as revoked. No draft can be checked with it and no "
        "run sealed with it from then on."
    ),
    mode="act",
    request=ItemRefRequest,
    reply=ItemStateReply,
    callers=frozenset({"person"}),
    person_only=True,
    surfaces=EVERYWHERE,
    summary="Mark one catalog version as revoked so future drafts and runs cannot use it.",
    use_when="The version is harmful or wrong. Retire is the mild form.",
    field_notes=_GOVERN_NOTE,
    constraints={
        "ref": (EXACT_REF,),
    },
    effect="destructive",
    refuses=("ITEM_INVALID", "ITEM_NOT_FOUND", "ITEM_ACT_REFUSED", "ITEM_STATE_REFUSED"),
    render=render_state,
    resource=ITEM,
    stores=(
        "functions.read_catalog_items",
        "functions.set_catalog_item_state",
        "internal.write_audit_row",
    ),
    repeat=Repeat("state", "The same reply with `changed: false`."),
    features=FEATURES,
)

CATALOG_APPROVE_TOOLS = OperationSpec(
    name="catalog_approve_tools",
    title="Approve an MCP server's tools",
    today="approve_definitions",
    today_facts=_today_facts(
        "Pin what a remote MCP server serves now as its approved tool definitions."
    ),
    mode="act",
    request=ApproveDefinitionsRequest,
    reply=ApproveDefinitionsReply,
    callers=frozenset({"person"}),
    person_only=True,
    surfaces=EVERYWHERE,
    summary="Pin what a remote MCP server serves now as its approved tool definitions.",
    use_when="A server changed its tools and sessions are refused until a person approves them.",
    field_notes={"ref": "The exact `mcp_server:item@version`."},
    constraints={
        "ref": (EXACT_REF,),
    },
    effect="external",
    refuses=(
        "ITEM_INVALID",
        "ITEM_NOT_FOUND",
        "ITEM_ACT_REFUSED",
        "ITEM_KIND_MISMATCH",
        "ITEM_STATE_REFUSED",
        "ITEM_BODY_INVALID",
        "REMOTE_SERVER_UNREADABLE",
    ),
    render=render_approved_tools,
    resource=ITEM,
    stores=(
        "functions.read_catalog_items",
        "functions.approve_item_definitions",
        "internal.write_audit_row",
    ),
    services=("remote_mcp",),
    repeat=Repeat(
        "content",
        "The same reply with `changed: false` while the server still serves the same tools.",
    ),
    features=FEATURES,
)


SPECS = (
    CATALOG_ORIENT,
    CATALOG_FIND,
    CATALOG_DESCRIBE,
    CATALOG_SHOW,
    CATALOG_LIST,
    CATALOG_PUT,
    CATALOG_RETIRE,
    CATALOG_REVOKE,
    CATALOG_APPROVE_TOOLS,
)
