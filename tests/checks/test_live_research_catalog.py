"""Defect: live research catalog items can drift or expose credentials outside their grant."""

import json
from pathlib import Path
from uuid import UUID

import pytest

from mission_control.bootstrap.vendor_mcp import vendor_mcp_client
from mission_control.domain.catalog.catalog_items import (
    ToolDefinition,
    read_item_file,
    with_definitions,
)
from mission_control.domain.catalog.item_bodies import validate_body
from mission_control.domain.engine.compiler.contracts.schema_dialect import find_outside_dialect
from mission_control.domain.surface.edge_types import TenantId

ROOT = Path(__file__).resolve().parents[2]
ITEMS = ROOT / "deployments/live-research/items"
TENANT = TenantId(UUID(int=1))


def test_deployment_uses_admissible_catalog_bodies_and_the_served_vendor_schema():
    inventory = json.loads(
        (ROOT / "evidence/proofs/coordinator-catalog/live-vendor-inventory.json").read_bytes()
    )
    for path in sorted(ITEMS.glob("*/*.yaml")):
        item = read_item_file(path.read_bytes(), path=path.relative_to(ITEMS).as_posix())
        if item.kind == "mcp_server":
            served = inventory[item.item]
            assert item.body["url"] == served["url"]
            assert item.body["tools"] == [served["tool"]]
            item = with_definitions(
                item, [ToolDefinition(served["tool"], "", served["input_schema"])]
            )
        if item.kind == "schema":
            assert not find_outside_dialect(item.body["document"])
        validate_body(item, production=True)


@pytest.mark.parametrize(
    ("tenant", "url", "header", "secret", "expected"),
    [
        (
            TENANT,
            "https://mcp.tavily.com/mcp/",
            "Authorization",
            "tavily_search_key",
            "Bearer example",
        ),
        (
            TENANT,
            "https://mcp.firecrawl.dev/v2/mcp",
            "authorization",
            "firecrawl_scrape_key",
            "Bearer second",
        ),
        (
            TenantId(UUID(int=2)),
            "https://mcp.tavily.com/mcp/",
            "Authorization",
            "tavily_search_key",
            None,
        ),
        (TENANT, "https://elsewhere.example/mcp/", "Authorization", "tavily_search_key", None),
        (TENANT, "https://mcp.tavily.com/mcp/?x=y", "Authorization", "tavily_search_key", None),
        (TENANT, "https://mcp.tavily.com/mcp/", "X-Forwarded-For", "tavily_search_key", None),
        (TENANT, "https://mcp.tavily.com/mcp/", "Authorization", "firecrawl_scrape_key", None),
    ],
)
def test_only_the_named_tenant_and_vendor_endpoint_receive_their_key(
    tenant, url, header, secret, expected
):
    client = vendor_mcp_client(
        True,
        {
            "MC_VENDOR_MCP_TENANT": str(TENANT),
            "TAVILY_API_KEY": "example",
            "FIRECRAWL_API_KEY": "second",
        },
    )
    assert client.resolve_secret(tenant, url, header, secret) == expected
