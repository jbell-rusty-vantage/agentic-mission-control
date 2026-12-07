"""A coordinator can inspect and reopen an authorized, ranked selection."""

from dataclasses import replace

import pytest

from mission_control.application.catalog.navigation import DescribeRequest, FindRequest, Navigation
from mission_control.application.ports.catalog_port import CatalogRefused
from mission_control.domain.engine.compiler.compile_types import CatalogItem, CatalogSlice
from mission_control.domain.surface.edge_types import Actor, CallContext


class VisibleCatalog:
    def __init__(self, items):
        self.items = {row.ref: row for row in items}
        self.generation = "one"

    async def read_items(self, tenant, principal, refs):
        return CatalogSlice(self.generation, {}, {ref: self.items[ref] for ref in refs})

    async def items_of_kind(self, tenant, principal, kind):
        return [item for item in self.items.values() if item.ref.partition(":")[0] == kind]


def item(ref, body):
    return CatalogItem(ref, "immutable-" + ref, "active", True, True, True, body)


@pytest.mark.asyncio
async def test_coordinator_compares_contracts_and_reopens_exact_feature_after_drift():
    harness = item(
        "harness_profile:worker@1",
        {
            "settings": {"provider": "provider:deep_agents@0.7.43"},
            "features": [
                {"key": "todo_list"},
                {"key": "model_call_limit", "params": {"run_limit": 12}},
            ],
        },
    )
    plain = item(
        "schema:notes@1",
        {"document": {"title": "Release notes", "description": "Plain text summary"}},
    )
    cited = item(
        "schema:sources@1",
        {
            "document": {
                "title": "Release findings",
                "description": "Cited summary with source identifiers",
                "required": ["source_ids"],
            }
        },
    )
    catalog = VisibleCatalog([harness, plain, cited])
    nav = Navigation(catalog, "table-1")
    call = CallContext(
        "tenant",
        "local",
        "owner",
        (Actor("coordinator", "agent"),),
        {"grant": "scoped"},
        "discovery",
        "mcp",
        None,
    )
    request = FindRequest("release summary with source identifiers", "schema", limit=1)
    first = await nav.find(call, request)
    assert first.total == 2 and first.results[0].ref == cited.ref
    second = await nav.find(call, replace(request, stamp=first.stamp, after=first.next))
    assert second.results[0].ref == plain.ref and second.next is None
    contract = await nav.describe(call, DescribeRequest(first.results[0].ref, first.stamp))
    assert '"required":["source_ids"]' in contract.body
    features = await nav.find(call, FindRequest("cap requests per run", "feature"))
    assert [row.ref for row in features.results] == [harness.ref + "#feature/model_call_limit"]
    ref = features.results[0].ref
    old = await nav.describe(call, DescribeRequest(ref, features.stamp))
    assert '"run_limit":12' in old.body and "todo_list" not in old.body
    catalog.generation = "two"
    with pytest.raises(CatalogRefused, match="CATALOG_STAMP_CHANGED"):
        await nav.describe(call, DescribeRequest(ref, old.stamp))
    refreshed = await nav.find(call, FindRequest(ref))
    reopened = await nav.describe(call, DescribeRequest(ref, refreshed.stamp))
    assert reopened.stamp != old.stamp and reopened.component == old.component
    assert refreshed.results[0].hash == old.component.hash
    assert reopened.body == old.body


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "ineligible",
    [
        {"admitted": False},
        {"granted": False},
        {"runnable": False},
        {"state": "retired"},
    ],
)
async def test_describe_rechecks_eligibility_after_ranking(ineligible):
    original = item("schema:release@1", {"document": {"title": "SDK release"}})
    replacement = replace(original, **ineligible)

    class ChangedCatalog(VisibleCatalog):
        async def read_items(self, tenant, principal, refs):
            result = await super().read_items(tenant, principal, refs)
            if original.ref in refs:
                return replace(result, items={original.ref: replacement})
            return result

    nav = Navigation(ChangedCatalog([original]), "table")
    call = CallContext(
        "tenant",
        "local",
        "owner",
        (Actor("coordinator", "agent"),),
        {"grant": "scoped"},
        "discovery",
        "mcp",
        None,
    )
    found = await nav.find(call, FindRequest("SDK release", "schema"))
    assert [row.ref for row in found.results] == [original.ref]
    with pytest.raises(CatalogRefused, match="ITEM_NOT_FOUND"):
        await nav.describe(call, DescribeRequest(original.ref, found.stamp))
