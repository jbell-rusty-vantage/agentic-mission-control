"""Defect: the provider reads count a page instead of the filtered set, lose the filters across
pages, find a provider the table does not hold, or show a detail longer than one line.

`ProviderCatalog` (U19) is a view of the provider table the process loaded; these cases read the
shipped table (`domain/search/table_data`), whose facts the unit names: one provider, pin 0.7.43,
106 capabilities, 22 of them in `rules_and_hooks`.
"""

import pytest

from mission_control.application.catalog.catalog_surface import (
    ProviderShowRequest,
    ProvidersRequest,
)
from mission_control.application.catalog.providers import DETAIL_CHARS, ProviderCatalog
from mission_control.application.ports.catalog_port import CatalogRefused
from mission_control.application.workflow.provider_source import (
    SHIPPED_PROVIDER_TABLE_DIR,
    read_provider_table,
)
from mission_control.domain.surface.operation_spec import Page

CATALOG = ProviderCatalog(read_provider_table(SHIPPED_PROVIDER_TABLE_DIR))


def test_the_list_names_each_provider_with_its_pin_and_counts() -> None:
    reply = CATALOG.list_providers(ProvidersRequest())
    assert reply.table_version == str(CATALOG.table.version)
    assert [line.provider for line in reply.providers] == ["provider:deep_agents"]
    line = reply.providers[0]
    assert (line.pin, line.session_class, line.runnable, line.capabilities) == (
        "0.7.43",
        "in_process",
        True,
        106,
    )
    assert line.levels == {"absent": 21, "emulated": 50, "native": 35}
    assert reply.page == Page(next=None, returned=1, more=False)
    assert CATALOG.list_providers(ProvidersRequest(after="provider:deep_agents")).providers == ()


def test_counts_are_over_the_filtered_set_and_pages_go_on_from_after() -> None:
    first = CATALOG.show(
        ProviderShowRequest(provider="deep_agents", group="rules_and_hooks", limit=8)
    )
    assert first.provider == "provider:deep_agents"
    assert first.levels == {"absent": 7, "emulated": 12, "native": 3}
    assert first.groups == {"rules_and_hooks": 22}
    assert len(first.capabilities) == 8
    assert first.page == Page(next="hook_at_after_tool", returned=8, more=True)
    rest = CATALOG.show(
        ProviderShowRequest(
            provider="provider:deep_agents", group="rules_and_hooks", after="hook_at_after_tool"
        )
    )
    assert rest.levels == first.levels
    assert len(rest.capabilities) == 14
    assert rest.page == Page(next=None, returned=14, more=False)
    keys = [line.key for line in (*first.capabilities, *rest.capabilities)]
    assert keys == sorted(set(keys)) and len(keys) == 22


def test_a_level_filter_keeps_that_level_alone() -> None:
    reply = CATALOG.show(ProviderShowRequest(provider="deep_agents", level="native", limit=100))
    assert set(reply.levels) == {"native"}
    assert sum(reply.groups.values()) == reply.levels["native"] == len(reply.capabilities) == 35


def test_a_provider_the_table_does_not_hold_is_not_found() -> None:
    with pytest.raises(CatalogRefused) as refused:
        CATALOG.show(ProviderShowRequest(provider="langgraph"))
    assert (refused.value.code, dict(refused.value.detail)) == (
        "ITEM_NOT_FOUND",
        {"ref": "langgraph"},
    )


def test_each_detail_fits_one_line() -> None:
    reply = CATALOG.show(ProviderShowRequest(provider="deep_agents", limit=100))
    rest = CATALOG.show(
        ProviderShowRequest(provider="deep_agents", limit=100, after=reply.page.next)
    )
    lines = (*reply.capabilities, *rest.capabilities)
    assert len(lines) == 106
    assert all(len(line.detail) <= DETAIL_CHARS for line in lines)
    assert any(line.detail.endswith("…") for line in lines)  # the table's longest is 175
