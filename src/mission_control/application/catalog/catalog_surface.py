"""Catalog operation contracts, examples and reply renderers.

The catalog describes the components and capabilities available to an agent or workflow.
An item is an immutable version addressed by a ref such as `skill:tavily-research@1`.
Putting a different body requires a new version; retirement and revocation change its state.

Discover with catalog_orient, catalog_find, catalog_describe, catalog_show and catalog_list.
Author with catalog_put, or copy a configured source's skills with catalog_import. Govern versions
with catalog_retire, catalog_revoke, catalog_approve_tools and catalog_admit (a person admits what
an agent put or imported). Read the provider table the process loaded with catalog_providers and
catalog_provider_show.
Materialization reads these specs, and the handlers and services use their request and reply types.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from mission_control.domain.catalog.catalog_items import EXACT_REF_PATTERN, ITEM_KINDS
from mission_control.domain.catalog.import_plan import SOURCE_NAME_PATTERN
from mission_control.domain.engine.compiler.compile_types import CellLevel
from mission_control.domain.search.provider_table import GROUPS
from mission_control.domain.surface.constraints import GivenWith, Length, OneOf, Pattern, Range
from mission_control.domain.surface.edge_types import JsonValue, PrincipalKind, Surface
from mission_control.domain.surface.operation_spec import (
    Completion,
    Example,
    OperationSpec,
    Page,
    Paging,
    Rendered,
    Repeat,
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
# A page of providers or of one provider's capabilities: 100 short lines fit one reply, and the
# shipped table's 106 capabilities take two pages.
PROVIDER_PAGE_MOST = 100
# A provider's name, with or without `provider:`, or a capability key (the `after` cursors); the
# shipped table's longest is under 40 characters.
PROVIDER_NAME_CHARS = 160
# A source's name, as the sources file spells it: the import plan's one grammar.
SOURCE_NAME = Pattern(
    SOURCE_NAME_PATTERN, "the name of a source this installation is configured with"
)
# One import names at most this many skill ids; Knowledge Services offers 11.
IMPORT_ITEMS_MOST = 64

# Keep orient and describe previews short when the catalog holds many rows or long documents.
_KIND_PREVIEW = 12
_FACET_PREVIEW = 8
_SUMMARY_PREVIEW = 200
_BODY_PREVIEW = 600
_BODY_LINES = 12
_CHILD_PREVIEW = 8
# Name the first two providers as next calls; `sha256:` and 12 digits identify a table.
_PROVIDER_PREVIEW = 2
_VERSION_PREVIEW = 19


Family = Literal["component", "tool", "capability", "workflow", "example"]
# What became of one item of an import.
ImportOutcome = Literal["would_put", "put", "unchanged", "refused"]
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
class ImportRequest:
    """The configured source to import from, the item ids to keep, and whether to write."""

    source: str
    items: tuple[str, ...] = ()
    dry_run: bool = False


@dataclass(frozen=True)
class ImportLine:
    """One item of an import: what happened to it, its hash and size, or why it was refused."""

    ref: str
    outcome: ImportOutcome
    hash: str | None
    files: int
    size: int  # bytes of the item document
    code: str | None  # the refusal's code when the outcome is "refused"
    reason: str | None


@dataclass(frozen=True)
class ImportReply:
    """Each item's line and the counts; `admitted` is false when an agent imported."""

    source: str
    format: str  # what the source says of itself, e.g. knowledge-skill-catalog/v2
    collection: str  # the collection each item names in its `source`
    dry_run: bool
    admitted: bool
    lines: tuple[ImportLine, ...]
    would_put: int
    put: int
    unchanged: int
    refused: int
    generation: str | None  # the catalog generation after the last put; None when none was put


@dataclass(frozen=True)
class AdmitReply:
    """The admitted version and whether this call admitted it."""

    ref: str
    admitted: bool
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
    page: Page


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


@dataclass(frozen=True)
class ProvidersRequest:
    """The page of providers to read."""

    limit: int = 25
    after: str | None = None


@dataclass(frozen=True)
class ProviderLine:
    """One provider: the pin every run on it records, its session, and its capability counts."""

    provider: str  # e.g. provider:deep_agents
    pin: str
    session_class: str
    runnable: bool
    capabilities: int
    levels: Mapping[str, int]  # how many capabilities at each level


@dataclass(frozen=True)
class ProvidersReply:
    """The provider table's version and a page of its providers."""

    table_version: str  # the provider table's hash
    providers: tuple[ProviderLine, ...]
    page: Page


@dataclass(frozen=True)
class ProviderShowRequest:
    """A provider, optional group and level filters, and the page of capabilities to read."""

    provider: str
    group: str | None = None
    level: CellLevel | None = None
    limit: int = 25
    after: str | None = None  # the last capability key of the page before


@dataclass(frozen=True)
class CapabilityLine:
    """One capability of a provider: its level, how stable and how proven it is."""

    key: str  # e.g. receive_files
    group: str  # e.g. into_stage
    level: str  # native: the provider does it; emulated: Mission Control does it; absent
    stability: str  # e.g. ga
    proof: str  # e.g. qualified: proven by a conformance suite
    detail: str  # one line, at most 160 characters


@dataclass(frozen=True)
class ProviderShowReply:
    """One provider's pin and a page of its capabilities, counted over the filtered set."""

    provider: str
    pin: str
    session_class: str
    runnable: bool
    table_version: str
    levels: Mapping[str, int]  # over every capability the filters keep, before paging
    groups: Mapping[str, int]  # the same, by group
    capabilities: tuple[CapabilityLine, ...]
    page: Page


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
        (f"catalog_list <same filters> after={reply.page.next}",) if reply.page.next else ()
    )
    return Rendered(
        f"{reply.page.returned} item version(s)" + (", more follow" if reply.page.more else ""),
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


def render_import(reply: ImportReply) -> Rendered:
    """Report each item of an import or a dry run, and who must admit what an agent imported.

    Args:
        reply: The import's lines and counts.

    Returns:
        The text and suggested next calls for display.
    """
    lines = tuple(
        f"{line.outcome:<10} {line.ref:<52} {line.files} file(s), {line.size:,} bytes"
        + (f"  {line.code}" if line.code else "")
        + (f" ({line.reason})" if line.code and line.reason else "")
        for line in reply.lines
    )
    if reply.dry_run:
        headline = (
            f"Dry run of {reply.source}: {reply.would_put} item(s) would be put, "
            f"{reply.refused} refused. Nothing was written."
        )
        return Rendered(headline, lines, (f"catalog_import source={reply.source}",))
    headline = (
        f"Imported from {reply.source}: {reply.put} put, {reply.unchanged} unchanged, "
        f"{reply.refused} refused"
    )
    if reply.admitted:
        return Rendered(headline, lines, (f"catalog_find collection={reply.collection}",))
    lines += (
        "not admitted: a person must admit each item (catalog_admit) before a run can use it",
    )
    return Rendered(headline, lines, ("catalog_list kind=skill state=active",))


def render_admit(reply: AdmitReply) -> Rendered:
    """Report whether this call admitted the version.

    Args:
        reply: The admitted version and whether this call changed it.

    Returns:
        The text and suggested next calls for display.
    """
    headline = f"Admitted {reply.ref}" if reply.changed else f"{reply.ref} was already admitted"
    return Rendered(
        headline, (f"catalog generation {reply.generation}",), (f"catalog_show ref={reply.ref}",)
    )


def _counts(counts: Mapping[str, int]) -> str:
    """`absent 7, emulated 12, native 3`: counts by name, in name order."""
    return ", ".join(f"{name} {count}" for name, count in sorted(counts.items()))


def render_providers(reply: ProvidersReply) -> Rendered:
    """Show each provider's pin and capability counts, and how to open one.

    Args:
        reply: The table's version and a page of providers.

    Returns:
        The text and suggested next calls for display.
    """
    lines = tuple(
        f"{line.provider:<26} pin {line.pin:<10} "
        f"{'runnable' if line.runnable else 'not runnable':<13}"
        f"{line.capabilities} capabilities ({_counts(line.levels)})"
        for line in reply.providers
    )
    next_calls = tuple(
        f"catalog_provider_show provider={line.provider}"
        for line in reply.providers[:_PROVIDER_PREVIEW]
    )
    if reply.page.next:
        next_calls += (f"catalog_providers after={reply.page.next}",)
    return Rendered(
        f"{reply.page.returned} provider(s) in table {reply.table_version[:_VERSION_PREVIEW]}…",
        lines,
        next_calls,
    )


def render_provider(reply: ProviderShowReply) -> Rendered:
    """Show a provider's pin, its counts and a page of capabilities, and how to go on.

    Args:
        reply: The provider and this page of its capabilities.

    Returns:
        The text and suggested next calls for display.
    """
    lines = (
        f"pin {reply.pin} · session {reply.session_class} · "
        f"runnable {'yes' if reply.runnable else 'no'}",
        f"levels: {_counts(reply.levels)}",
        f"groups: {_counts(reply.groups)}",
        *(
            f"{line.level:<8} {line.key:<26} {line.detail or f'({line.stability}, {line.proof})'}"
            for line in reply.capabilities
        ),
    )
    next_calls: tuple[str, ...] = ()
    if reply.page.next:
        # The reply does not repeat the request's filters, so the line asks for them again.
        next_calls += (
            f"catalog_provider_show provider={reply.provider} after={reply.page.next} "
            "<same filters>",
        )
    next_calls += (
        # The provider's catalog rows (its features and capabilities) carry its ref at the pin.
        f"catalog_find provider={reply.provider}@{reply.pin}",
        "workflow_fit stage=<stage pointer> <manifest>",
    )
    return Rendered(
        f"{reply.provider}: {sum(reply.levels.values())} capabilities", lines, next_calls
    )


CATALOG_ORIENT = OperationSpec(
    name="catalog_orient",
    title="Orient: what can be searched",
    today="orient",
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
            reply=lambda: OrientReply(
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
            reply=lambda: FindReply(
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
            reply=lambda: DescribeReply(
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
            reply=lambda: ShowItemReply(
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
        "page", "request `limit` (10, 25 or 100) and `after` (a ref); reply `page`", True
    ),
    refuses=("ITEM_INVALID",),
    render=render_list,
    stores=("reads.list_catalog_items", "functions.tenant_application"),
    features=FEATURES,
    examples=(
        Example(
            "List active skills",
            {"kind": "skill", "state": "active", "limit": 10},
            reply=lambda: ListItemsReply(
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
                page=Page(next=None, returned=2, more=False),
            ),
        ),
    ),
)

CATALOG_PUT = OperationSpec(
    name="catalog_put",
    title="Put a component version",
    today="put_item",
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
            reply=lambda: PutItemReply(
                ref="hook:report-written@1", hash="sha256:e19c…", generation="c1f0e3", created=True
            ),
        ),
    ),
)


CATALOG_IMPORT = OperationSpec(
    name="catalog_import",
    title="Import skills from a source",
    status="new",
    mode="act",
    request=ImportRequest,
    reply=ImportReply,
    callers=PEOPLE_AND_AGENTS,
    surfaces=EVERYWHERE,
    summary="Copy a configured source's skills into the catalog as pinned versions.",
    use_when="A source such as Knowledge Services published skills; `dry_run` first shows what "
    "would be put.",
    field_notes={
        "source": "A source this installation is configured with, e.g. knowledge_services.",
        "items": "Only these skill ids; empty means every skill the source offers.",
        "dry_run": "true: check every item and write nothing.",
    },
    constraints={
        "source": (SOURCE_NAME,),
        "items": (Length(0, IMPORT_ITEMS_MOST, "items"),),
    },
    effect="writes",
    refuses=("IMPORT_SOURCE_UNKNOWN",),
    render=render_import,
    resource=("import_source", "source"),
    stores=(
        "functions.catalog_item_granted",
        "functions.put_catalog_item",
        "internal.write_audit_row",
        "internal.bump_catalog_generation",
        "functions.tenant_application",
    ),
    services=("filesystem",),
    repeat=Repeat(
        "content",
        "Every line `unchanged`. Each item is put under a request id derived from yours and its "
        "ref, so each item has its own audit row and a repeat lands on the same rows.",
        derives=("one request id per item",),
    ),
    completion=Completion(
        "now",
        says="Items an agent imports are not admitted: a person admits each one (catalog_admit) "
        "before a run can use it.",
    ),
    features=FEATURES,
    examples=(
        Example(
            "Dry run of Knowledge Services",
            {"source": "knowledge_services", "dry_run": True},
            reply=lambda: ImportReply(
                source="knowledge_services",
                format="knowledge-skill-catalog/v2",
                collection="knowledge-services",
                dry_run=True,
                admitted=False,
                lines=(
                    ImportLine(
                        ref="skill:knowledge-db@1.1.0",
                        outcome="would_put",
                        hash="sha256:3f1c…",
                        files=1,
                        size=7_890,
                        code=None,
                        reason=None,
                    ),
                ),
                would_put=1,
                put=0,
                unchanged=0,
                refused=0,
                generation=None,
            ),
        ),
        Example(
            "A source this installation is not configured with",
            {"source": "somewhere_else", "dry_run": True},
            expect="IMPORT_SOURCE_UNKNOWN",
        ),
    ),
)

_GOVERN_NOTE = {"ref": "The exact version: `kind:item@version`."}

CATALOG_RETIRE = OperationSpec(
    name="catalog_retire",
    title="Retire a component version",
    today="retire_item",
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
            reply=lambda: ItemStateReply(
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

CATALOG_ADMIT = OperationSpec(
    name="catalog_admit",
    title="Admit a component version",
    status="new",
    mode="act",
    request=ItemRefRequest,
    reply=AdmitReply,
    callers=frozenset({"person"}),
    person_only=True,
    surfaces=EVERYWHERE,
    summary="Admit a version an agent put or imported, so that runs may use it.",
    use_when="An agent put or imported an item and you have read it (catalog_show).",
    field_notes=_GOVERN_NOTE,
    constraints={
        "ref": (EXACT_REF,),
    },
    effect="writes",
    refuses=("ITEM_INVALID", "ITEM_NOT_FOUND", "ITEM_ACT_REFUSED", "ITEM_STATE_REFUSED"),
    render=render_admit,
    resource=ITEM,
    stores=(
        "functions.read_catalog_items",
        "functions.admit_catalog_item",
        "internal.write_audit_row",
        "internal.bump_catalog_generation",
    ),
    repeat=Repeat("state", "The same reply with `changed: false`."),
    features=FEATURES,
    examples=(
        Example(
            "Admit an imported skill",
            {"ref": "skill:knowledge-research@1.1.0"},
            reply=lambda: AdmitReply(
                ref="skill:knowledge-research@1.1.0",
                admitted=True,
                generation="c1f0e5",
                changed=True,
            ),
        ),
    ),
)

_PROVIDER_PAGING = Paging(
    "page", "request `limit` (1-100) and `after`; reply `page`, the standard", standard=True
)
# The shipped table's version: the examples show the table this release reads.
_TABLE_VERSION = "sha256:081385743faa757bc2a86e3629ebc2f647b9d52efd52736b48d06958a6c93159"

CATALOG_PROVIDERS = OperationSpec(
    name="catalog_providers",
    title="List providers",
    status="new",
    mode="read",
    request=ProvidersRequest,
    reply=ProvidersReply,
    callers=frozenset({"person", "agent", "run"}),
    surfaces=EVERYWHERE,
    summary="List the agent providers this installation knows, each with its pin and capability "
    "counts by level.",
    use_when="Choosing which provider a stage should run on.",
    field_notes={
        "limit": "Providers per page, 1 to 100.",
        "after": "The previous reply's `page.next`, to read the next page.",
    },
    constraints={
        "limit": (Range(1, PROVIDER_PAGE_MOST),),
        "after": (Length(1, PROVIDER_NAME_CHARS),),
    },
    effect="reads",
    bounded_by=("limit",),
    paging=_PROVIDER_PAGING,
    render=render_providers,
    services=("provider_table",),
    features=FEATURES,
    examples=(
        Example(
            "List the providers",
            {},
            reply=lambda: ProvidersReply(
                table_version=_TABLE_VERSION,
                providers=(
                    ProviderLine(
                        provider="provider:deep_agents",
                        pin="0.7.43",
                        session_class="in_process",
                        runnable=True,
                        capabilities=106,
                        levels={"absent": 21, "emulated": 50, "native": 35},
                    ),
                ),
                page=Page(next=None, returned=1, more=False),
            ),
            offline=True,
        ),
    ),
)


def _hook(key: str, level: str, proof: str) -> CapabilityLine:
    """One rules-and-hooks capability line of the example below."""
    return CapabilityLine(
        key=key, group="rules_and_hooks", level=level, stability="ga", proof=proof, detail=""
    )


CATALOG_PROVIDER_SHOW = OperationSpec(
    name="catalog_provider_show",
    title="Show a provider's capabilities",
    status="new",
    mode="read",
    request=ProviderShowRequest,
    reply=ProviderShowReply,
    callers=frozenset({"person", "agent", "run"}),
    surfaces=EVERYWHERE,
    summary="Show what one provider (e.g. deep_agents) can do: each capability and its level, "
    "counted by level and group.",
    use_when="Choosing a provider, or finding why a stage does not fit one.",
    field_notes={
        "provider": "The provider, e.g. deep_agents or provider:deep_agents.",
        "group": "One capability group, e.g. rules_and_hooks, subagents, record, window.",
        "level": "native: the provider does it; emulated: Mission Control does it; absent: no one.",
        "limit": "Capability lines per page, 1 to 100.",
        "after": "The previous reply's `page.next`, with the same group and level.",
    },
    constraints={
        "provider": (Length(1, PROVIDER_NAME_CHARS),),
        "group": (OneOf(GROUPS),),
        "limit": (Range(1, PROVIDER_PAGE_MOST),),
        "after": (Length(1, PROVIDER_NAME_CHARS),),
    },
    effect="reads",
    bounded_by=("limit",),
    paging=_PROVIDER_PAGING,
    refuses=("ITEM_NOT_FOUND",),
    render=render_provider,
    resource=("provider", "provider"),
    services=("provider_table",),
    features=FEATURES,
    examples=(
        Example(
            "Deep Agents: rules and hooks",
            {"provider": "deep_agents", "group": "rules_and_hooks", "limit": 8},
            reply=lambda: ProviderShowReply(
                provider="provider:deep_agents",
                pin="0.7.43",
                session_class="in_process",
                runnable=True,
                table_version=_TABLE_VERSION,
                levels={"absent": 7, "emulated": 12, "native": 3},
                groups={"rules_and_hooks": 22},
                capabilities=(
                    _hook("hook_at_after_compaction", "absent", "documented"),
                    _hook("hook_at_after_file_edit", "emulated", "qualified"),
                    _hook("hook_at_after_mcp", "emulated", "qualified"),
                    _hook("hook_at_after_model", "emulated", "qualified"),
                    _hook("hook_at_after_session", "absent", "documented"),
                    _hook("hook_at_after_shell", "emulated", "documented"),
                    _hook("hook_at_after_subagent", "absent", "documented"),
                    _hook("hook_at_after_tool", "emulated", "qualified"),
                ),
                page=Page(next="hook_at_after_tool", returned=8, more=True),
            ),
            offline=True,
        ),
        Example(
            "A provider the table does not hold",
            {"provider": "langgraph"},
            expect="ITEM_NOT_FOUND",
            offline=True,
        ),
        Example(
            "A page size above the limit is refused at the edge",
            {"provider": "deep_agents", "limit": 500},
            expect="REQUEST_INVALID",
            offline=True,
        ),
        Example(
            "A group the table does not have is refused at the edge",
            {"provider": "deep_agents", "group": "nothing"},
            expect="REQUEST_INVALID",
            offline=True,
        ),
    ),
)


SPECS = (
    CATALOG_ORIENT,
    CATALOG_FIND,
    CATALOG_DESCRIBE,
    CATALOG_SHOW,
    CATALOG_LIST,
    CATALOG_PUT,
    CATALOG_IMPORT,
    CATALOG_RETIRE,
    CATALOG_REVOKE,
    CATALOG_APPROVE_TOOLS,
    CATALOG_ADMIT,
    CATALOG_PROVIDERS,
    CATALOG_PROVIDER_SHOW,
)
