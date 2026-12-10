"""The search index of an item: each kind's rows, its facets, and the retry on a moved pin."""

import json
from pathlib import Path
from typing import get_args

import pytest

from mission_control.application.authoring.provider_source import read_provider_table
from mission_control.application.catalog.search import CatalogSearch
from mission_control.application.ports.catalog_port import CatalogRead, StoredItem
from mission_control.domain.agents.remote_definitions import definitions_hash
from mission_control.domain.catalog.catalog_items import ToolDefinition
from mission_control.domain.catalog.component_discovery import normalize, search_docs
from mission_control.domain.catalog.workflow_outline import FORMS, PLACEMENTS
from mission_control.domain.engine.compiler.compile_types import CatalogItem
from mission_control.domain.engine.compiler.manifest_types import Form, Placement

TABLE = Path(__file__).resolve().parents[3] / "src/mission_control/domain/search/table_data"


def item(ref, body, tool_definitions=None):
    return CatalogItem(ref, "immutable-" + ref, "active", True, True, True, body, tool_definitions)


def by_ref(rows):
    return {row["doc_ref"]: row for row in rows}


def test_root_first_and_unicode_title_key():
    rows = search_docs(
        item("schema:unicode@1", {"document": {"title": "Ｓtraße café", "description": "Ångström"}})
    )
    assert rows[0]["doc_ref"] == "schema:unicode@1" and rows[0]["parent_ref"] is None
    assert rows[0]["facets"]["title_key"] == normalize("STRASSE café") == "strasse café"
    assert rows[0]["summary"] == "Ångström"


def test_skill_files_examples_and_source():
    skill = item(
        "skill:funding-history@1",
        {
            "files": {
                "SKILL.md": "---\nname: funding-history\ndescription: Trace a company's rounds.\n"
                "---\n# Steps\nRead filings.",
                "scripts/fetch.py": "# Fetch filings\nprint(1)",
                "examples/acme.md": "# Acme Corp rounds\n...",
            },
            "source": {"collection": "firecrawl/skills", "commit": "abc", "license": "MIT"},
        },
    )
    rows = by_ref(search_docs(skill))
    root = rows["skill:funding-history@1"]
    assert (root["family"], root["kind"], root["summary"]) == (
        "component",
        "skill",
        "Trace a company's rounds.",
    )
    assert root["facets"]["collection"] == "firecrawl/skills" and "name:" not in root["body"]
    file = rows["skill:funding-history@1#file/scripts/fetch.py"]
    assert (file["kind"], file["summary"], file["parent_ref"]) == (
        "file",
        "Fetch filings",
        "skill:funding-history@1",
    )
    example = rows["skill:funding-history@1#example/examples/acme.md"]
    assert (example["family"], example["facets"]["collection"]) == ("example", "firecrawl/skills")


def test_server_tools_carry_server_and_allowlist():
    tools = (
        {
            "name": "search",
            "description": "Search the web.",
            "inputSchema": {"properties": {"query": {"description": "what to find"}}},
        },
        {"name": "crawl", "description": "Crawl a site."},
    )
    server = item(
        "mcp_server:web@2",
        {"transport": "http", "tools": ["search"]},
        {"tools": list(tools), "hash": "sha256:" + "0" * 64},
    )
    rows = by_ref(search_docs(server))
    assert rows["mcp_server:web@2"]["summary"] == "MCP server over http serving 2 tools"
    search = rows["mcp_server:web@2#tool/search"]
    assert search["family"] == "tool" and search["facets"]["server"] == "mcp_server:web@2"
    assert search["facets"]["enabled"] is True and "query: what to find" in search["body"]
    assert rows["mcp_server:web@2#tool/crawl"]["facets"]["enabled"] is False


def test_provider_features_and_capabilities_from_the_table():
    table = read_provider_table(TABLE)
    key = table.providers()[0]
    row = table.row(key)
    rows = by_ref(search_docs(item(f"{key}@{row.pin}", {}), table))
    capabilities = [r for r in rows.values() if r["family"] == "capability"]
    assert len(capabilities) == len(row.cells)
    assert all(r["facets"]["provider"] == f"{key}@{row.pin}" for r in capabilities)
    assert any(r["kind"] == "feature" for r in rows.values())


def test_harness_feature_keeps_its_own_settings():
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
    rows = by_ref(search_docs(harness))
    feature = rows["harness_profile:worker@1#feature/model_call_limit"]
    assert json.loads(feature["body"]) == {"key": "model_call_limit", "params": {"run_limit": 12}}
    assert rows["harness_profile:worker@1"]["facets"]["uses"] == ["provider:deep_agents@0.7.43"]


def test_workflow_stages_and_examples():
    workflow = item(
        "workflow:deep-research@1",
        {
            "title": "deep-research",
            "description": "Research a topic and write an evidence report.",
            "inputs": [{"name": "topic", "form": "text"}],
            "exports": [{"name": "report", "from": "write.report", "schema": "schema:report@1"}],
            "stages": [
                {
                    "key": "write",
                    "kind": "agent",
                    "summary": "Write the report",
                    "outputs": ["report"],
                }
            ],
            "examples": [
                {
                    "name": "sdk-releases",
                    "description": "Agent SDK releases",
                    "inputs": {"topic": "agent SDKs"},
                }
            ],
        },
    )
    rows = by_ref(search_docs(workflow))
    root = rows["workflow:deep-research@1"]
    assert root["family"] == "workflow" and root["facets"]["stage_kinds"] == ["agent"]
    assert root["facets"]["uses"] == ["schema:report@1"]
    assert rows["workflow:deep-research@1#stage/write"]["kind"] == "stage"
    example = rows["workflow:deep-research@1#example/sdk-releases"]
    assert example["family"] == "example" and example["facets"]["launchable"] is True


@pytest.mark.asyncio
async def test_same_ref_reindexes_current_definition_pin_after_losing_compare_and_set():
    ref = "mcp_server:changing@1"
    old = (ToolDefinition("tool", "old", {}),)
    new = (ToolDefinition("tool", "new", {}),)
    pins = [definitions_hash(d) for d in (old, new)]

    class CompetingPublisher:
        def __init__(self):
            self.indexed = []

        async def navigate(self, tenant, principal, mode, request):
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

        async def index_search(self, tenant, principal, exact, digest, pin, docs):
            self.indexed.append(pin)
            return len(self.indexed) == 2

    port = CompetingPublisher()
    catalog = CatalogSearch(port, None, "version")
    assert await catalog.read_search_page("tenant", "principal", "orient", {}) == {
        "generation": "new",
        "reply": {},
    }
    assert port.indexed == pins


def test_orient_describes_every_form_and_placement():
    """`orient`'s delivery and submission tables cover exactly the manifest's forms and
    placements (plus `select` and `absent`), so a new form or placement must be described."""
    assert set(FORMS) == set(get_args(Form))
    assert set(PLACEMENTS) == set(get_args(Placement)) | {"select", "absent"}
