"""What each agent provider of this installation can do, read from the loaded provider table.

The provider table (`domain/search/provider_table.py`) is read once when a process starts, from
`MC_PROVIDER_TABLE_DIR`; compile and `workflow_fit` judge stages against it. `catalog_providers`
and `catalog_provider_show` show the same table to a person or an agent choosing a provider: one
line per provider with its pin and capability counts, and one provider's capabilities with their
levels, filtered by group or level, a standard page at a time.
"""

from collections import Counter
from collections.abc import Iterable, Mapping

from mission_control.application.catalog.catalog_surface import (
    CapabilityLine,
    ProviderLine,
    ProviderShowReply,
    ProviderShowRequest,
    ProvidersReply,
    ProvidersRequest,
)
from mission_control.application.ports.catalog_port import CatalogRefused
from mission_control.domain.search.provider_table import (
    Capability,
    ProviderRow,
    ProviderTable,
    StoredCell,
)
from mission_control.domain.surface.operation_spec import Page

# A capability's detail is one line of a page of up to 100. The table's longest is 175
# characters; past 160 the line is cut and ends in "…". The whole text is the summary of the
# capability's catalog row (`catalog_describe ref=<provider ref>#capability/<key>`).
DETAIL_CHARS = 160
# The prefix of every provider's name in the table and the catalog (`provider:deep_agents`).
PROVIDER_PREFIX = "provider:"


class ProviderCatalog:
    """What each agent provider of this installation can do: a view of the provider table the
    process loaded at start. Pure: no database, no clock.

    Used by: CatalogHandlers.catalog_providers, CatalogHandlers.catalog_provider_show.
    Calls: ProviderTable (domain/search/provider_table.py).
    """

    def __init__(self, table: ProviderTable) -> None:
        self.table = table

    def list_providers(self, request: ProvidersRequest) -> ProvidersReply:
        """List the providers after `request.after`, in name order, each with its counts.

        Args:
            request: The page size and the previous page's `next`.

        Returns:
            The table's version, one line per provider on this page, and the page.
        """
        names = [
            name for name in self.table.providers() if request.after is None or name > request.after
        ]
        shown = names[: request.limit]
        lines = tuple(_provider_line(self._row(name)) for name in shown)
        return ProvidersReply(
            table_version=str(self.table.version),
            providers=lines,
            page=_page(shown, more=len(names) > len(shown)),
        )

    def show(self, request: ProviderShowRequest) -> ProviderShowReply:
        """Show one provider's capabilities: those of the group and level asked for, one page.

        The counts by level and by group are over every capability the filters keep, before
        paging, so the headline says how many there are while the page shows `limit` of them.

        Args:
            request: The provider (`deep_agents` or `provider:deep_agents`), the filters and
                the page.

        Returns:
            The provider's pin and session, the counts, and this page of capability lines.

        Raises:
            CatalogRefused: ITEM_NOT_FOUND for a provider the table does not hold.
        """
        name = provider_name(request.provider)
        row = self.table.row(name)
        if row is None:
            raise CatalogRefused("ITEM_NOT_FOUND", None, {"ref": request.provider})
        kept = self._filtered(row, request.group, request.level)
        rest = [pair for pair in kept if request.after is None or pair[0].key > request.after]
        shown = rest[: request.limit]
        return ProviderShowReply(
            provider=name,
            pin=row.pin,
            session_class=row.session_class,
            runnable=row.runnable,
            table_version=str(self.table.version),
            levels=_counted(cell.level for _, cell in kept),
            groups=_counted(capability.group for capability, _ in kept),
            capabilities=tuple(_capability_line(capability, cell) for capability, cell in shown),
            page=_page([capability.key for capability, _ in shown], more=len(rest) > len(shown)),
        )

    def _row(self, name: str) -> ProviderRow:
        """The row of a provider the table lists (it always has one)."""
        row = self.table.row(name)
        assert row is not None, name
        return row

    def _filtered(
        self, row: ProviderRow, group: str | None, level: str | None
    ) -> list[tuple[Capability, StoredCell]]:
        """The provider's capabilities in key order, kept when they match the group and level."""
        kinds = {capability.key: capability for capability in self.table.capabilities()}
        return [
            (kinds[key], cell)
            for key, cell in sorted(row.cells.items())
            if (group is None or kinds[key].group == group)
            and (level is None or cell.level == level)
        ]


def provider_name(given: str) -> str:
    """The table's name for a provider given with or without its prefix: `provider:deep_agents`."""
    return given if given.startswith(PROVIDER_PREFIX) else f"{PROVIDER_PREFIX}{given}"


def _provider_line(row: ProviderRow) -> ProviderLine:
    return ProviderLine(
        provider=row.provider,
        pin=row.pin,
        session_class=row.session_class,
        runnable=row.runnable,
        capabilities=len(row.cells),
        levels=_counted(cell.level for cell in row.cells.values()),
    )


def _capability_line(capability: Capability, cell: StoredCell) -> CapabilityLine:
    detail = cell.detail or ""
    if len(detail) > DETAIL_CHARS:
        detail = detail[: DETAIL_CHARS - 1] + "…"
    return CapabilityLine(
        key=capability.key,
        group=capability.group,
        level=cell.level,
        stability=cell.stability,
        proof=cell.proof_state,
        detail=detail,
    )


def _counted(values: Iterable[str]) -> Mapping[str, int]:
    """How many times each value occurs, by value in name order (so a reply is always the same)."""
    return dict(sorted(Counter(values).items()))


def _page(keys: list[str], *, more: bool) -> Page:
    """The standard page: `next` is the last key shown when another page follows."""
    return Page(next=keys[-1] if more and keys else None, returned=len(keys), more=more)
