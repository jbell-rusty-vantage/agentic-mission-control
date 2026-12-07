"""Defect: concurrent calls, lost replies or worker restarts can exceed a fixture budget."""

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import jsonschema
import pytest
from tools.dev.live_research_worker import (
    Budget,
    bounded_arguments,
    prepare,
    readable_page,
    search_urls,
    validate_output,
)


def test_sealed_research_budget(tmp_path):
    run = str(uuid4())
    digest = "sha256:" + "a" * 64
    seal = {
        "run_id": run,
        "stages": {
            "discover": {"configuration_hash": digest, "tool": "tavily_search"},
            "read": {"configuration_hash": digest, "tool": "firecrawl_scrape"},
        },
    }
    path = tmp_path / "budget.db"
    prepare(path, seal)
    with pytest.raises(FileExistsError):
        prepare(path, seal)
    worker = SimpleNamespace(
        unit=SimpleNamespace(run_id=run, address="discover"), configuration_hash=digest
    )

    def attempt(_):
        try:
            return Budget(path).reserve(worker, "model")
        except RuntimeError:
            return None

    with ThreadPoolExecutor(max_workers=8) as pool:
        admitted = [n for n in pool.map(attempt, range(10)) if n]
    assert len(admitted) == 2
    budget = Budget(path)
    budget.settle(admitted[0], None)
    assert attempt(0) is None
    budget.settle(admitted[0], {"prompt_tokens": 2000, "completion_tokens": 200})
    assert attempt(0)
    with pytest.raises(RuntimeError, match="outside"):
        budget.reserve(worker, "firecrawl_scrape")
    for _ in range(3):
        budget.reserve(worker, "tavily_search")
    with pytest.raises(RuntimeError, match="exhausted"):
        budget.reserve(worker, "tavily_search")
    worker.unit.run_id = str(uuid4())
    with pytest.raises(RuntimeError, match="outside"):
        budget.reserve(worker, "model")


def test_paid_tool_options():
    scrape = {"url": "https://example.org/release", "objective": "Read the release date"}
    assert bounded_arguments("firecrawl_scrape", scrape) == {
        **scrape,
        "formats": ["markdown"],
        "parsers": [],
        "onlyMainContent": True,
        "domainTools": False,
        "proxy": "basic",
    }
    expensive = {
        "proxy": "auto",
        "formats": ["json"],
        "parsers": ["pdf"],
        "domainTools": True,
        "toolDetail": "summary",
        "maxAge": 0,
    }
    assert bounded_arguments("firecrawl_scrape", {**scrape, **expensive}) == bounded_arguments(
        "firecrawl_scrape", scrape
    )
    advanced = {
        "query": "SDK",
        "max_results": 5,
        "include_published_date": True,
        "search_depth": "advanced",
        "include_domains": ["github.com"],
    }
    assert bounded_arguments("tavily_search", advanced) == {
        "query": "SDK",
        "max_results": 2,
        "search_depth": "basic",
        "include_domains": ["github.com"],
    }
    assert bounded_arguments("firecrawl_scrape", {"url": scrape["url"]})["objective"]
    with pytest.raises(ValueError):
        bounded_arguments("firecrawl_scrape", {"url": "http://bad.test"})


def test_carry_prior_unsettled_reservations_and_exclude_old_evidence(tmp_path):
    seal = {
        "run_id": str(uuid4()),
        "stages": {
            "discover": {"configuration_hash": "sha256:" + "a" * 64, "tool": "tavily_search"},
            "report": {"configuration_hash": "sha256:" + "b" * 64, "tool": "firecrawl_scrape"},
        },
    }

    def worker():
        return SimpleNamespace(
            unit=SimpleNamespace(run_id=seal["run_id"], address="discover"),
            configuration_hash=seal["stages"]["discover"]["configuration_hash"],
        )

    old = tmp_path / "first.db"
    prepare(old, seal)
    budget = Budget(old)
    budget.reserve(worker(), "model")
    attempt = budget.reserve(worker(), "tavily_search")
    budget.dispatched(attempt, {"query": "old run"})
    budget.record_result(attempt, SimpleNamespace(text="ok", is_error=False), {"https://old.test/"})
    seal["run_id"] = str(uuid4())
    new = tmp_path / "second.db"
    prepare(new, seal, old)
    current = Budget(new)
    assert current.observed_urls("discover", "tavily_search") == set()
    current.reserve(worker(), "model")
    with pytest.raises(RuntimeError, match="budget exhausted"):
        current.reserve(worker(), "model")


def test_vendor_backed_outputs():
    rows = [
        {"sdk": sdk, "source_id": sdk + "-1", "url": "https://example.org/" + sdk}
        for sdk in ["openai", "anthropic", "temporal"]
    ]
    urls = {r["url"] for r in rows}
    delivered = {(r["sdk"], r["source_id"], r["url"]) for r in rows}
    tavily = (
        "Request ID: test\nDetailed Results:\n\nTitle: Official releases\nID: xyz\nURL: "
        + rows[0]["url"]
        + "\nContent: Link to https://unselected.test"
    )
    assert search_urls(tavily) == {rows[0]["url"]}
    assert readable_page('{"markdown":"Release 1","metadata":{"statusCode":200}}')
    assert not readable_page('{"markdown":"Not found","metadata":{"statusCode":404}}')
    assert not readable_page('{"error":"No credits"}')
    assert readable_page('{"markdown":"Release 1.2.3"}\nconversationId: other')
    assert readable_page('[{"type":"text","text":"# v1.2.3 release notes"}]')
    assert not readable_page("conversationId: abc")
    validate_output("tavily_search", {"sources": rows}, urls)
    with pytest.raises(ValueError, match="exact HTTPS URLs"):
        validate_output("tavily_search", {"sources": rows}, set())
    report = {
        "sdks": [
            {"sdk": r["sdk"], "citations": [{"source_id": r["source_id"], "url": r["url"]}]}
            for r in rows
        ]
    }
    validate_output("firecrawl_scrape", report, urls, delivered)
    with pytest.raises(ValueError, match="successful page read"):
        validate_output("firecrawl_scrape", report, set(), delivered)
    report["sdks"][0]["citations"][0]["source_id"] = "another"
    with pytest.raises(ValueError, match="successful page read"):
        validate_output("firecrawl_scrape", report, urls, delivered)


def test_bounded_wire_arguments_validate_against_admitted_vendor_schemas():
    root = Path(__file__).resolve().parents[2]
    inventory = json.loads(
        (root / "evidence/proofs/coordinator-catalog/live-vendor-inventory.json").read_bytes()
    )
    examples = {
        "tavily": {"query": "Three SDKs", "search_depth": "advanced", "max_results": 5},
        "firecrawl": {"url": "https://pypi.org/project/openai/", "formats": ["json"]},
    }
    for vendor, row in inventory.items():
        sent = bounded_arguments(row["tool"], examples[vendor])
        jsonschema.validate(sent, row["input_schema"])
