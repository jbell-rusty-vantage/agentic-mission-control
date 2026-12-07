"""The offline projection preserves description bytes and the ranker sees only eligible rows."""

import json
from dataclasses import replace

import pytest

from mission_control.application.catalog.catalog import Catalog
from mission_control.application.ports.catalog_port import CatalogRead, StoredItem
from mission_control.domain.agents.remote_definitions import definitions_hash
from mission_control.domain.catalog.catalog_items import ToolDefinition
from mission_control.domain.catalog.component_discovery import components, projection, ranked
from mission_control.domain.engine.compiler.compile_types import CatalogItem


def item(ref, body):
    return CatalogItem(ref, "immutable-" + ref, "active", True, True, True, body)


def test_exact_feature_body_and_unicode_terms_are_projected_once():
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
    feature = next(p for p in projection(harness) if p["component"]["title"] == "model_call_limit")
    assert feature["body"] == '{"key":"model_call_limit","params":{"run_limit":12}}'
    assert feature["terms"] == [
        "call",
        "cap",
        "limit",
        "model",
        "or",
        "per",
        "requests",
        "run",
        "thread",
    ]
    schema = item(
        "schema:unicode@1", {"document": {"title": "Ｓtraße café", "description": "Ångström"}}
    )
    assert projection(schema)[0]["terms"] == ["café", "strasse", "ångström"]
    assert json.loads(projection(schema)[0]["body"]) == schema.body
    assert ranked(components([schema]), "STRASSE café", "schema")[0][1] == "exact title"


@pytest.mark.parametrize(
    "ineligible",
    [
        {"admitted": False},
        {"granted": False},
        {"runnable": False},
        {"state": "retired"},
    ],
)
def test_ineligible_items_produce_no_discovery_rows(ineligible):
    original = item("schema:release@1", {"document": {"title": "SDK release"}})
    assert projection(replace(original, **ineligible)) == []


@pytest.mark.asyncio
async def test_same_ref_reprojects_current_definition_pin_after_losing_compare_and_set():
    ref = "mcp_server:changing@1"
    old = (ToolDefinition("tool", "old", {}),)
    new = (ToolDefinition("tool", "new", {}),)
    pins = [definitions_hash(d) for d in (old, new)]

    class CompetingPublisher:
        def __init__(self):
            self.indexed = []

        async def navigate(self, tenant, principal, request):
            if len(self.indexed) < 2:
                return {"missing": [ref]}
            return {"generation": "new", "reply": {}}

        async def read(self, tenant, principal, refs):
            idx = len(self.indexed)
            stored = StoredItem(
                ref,
                "digest",
                "active",
                True,
                True,
                True,
                json.dumps({"ref": ref, "body": {}}).encode(),
                (old, new)[idx],
                pins[idx],
                None,
                None,
            )
            return CatalogRead(str(idx), {ref: ref}, {ref: stored})

        async def index_projection(self, tenant, principal, exact, digest, pin, entries):
            self.indexed.append(pin)
            return len(self.indexed) == 2

    port = CompetingPublisher()
    catalog = Catalog(port, None, False, "principal")
    assert await catalog.navigate("tenant", "principal", {"mode": "orient"}) == {
        "generation": "new",
        "reply": {},
    }
    assert port.indexed == pins
