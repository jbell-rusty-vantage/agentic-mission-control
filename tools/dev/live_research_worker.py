"""Run the installed work process with a persistent, run-specific USD 2 research budget.

The operator prepares the budget once from the sealed run and its two stage configuration
hashes. Restarting the work process reuses the same file. Lost responses retain the full
reservation. Only actual OpenAI usage releases the unused part of a model reservation.
"""

import argparse
import hashlib
import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

# Named statements for this worker's local SQLite budget (separate from the mission database).
SQL = {
    part.split("\n", 1)[0]: part.split("\n", 1)[1].strip()
    for part in Path(__file__)
    .with_name("live_research_budget.sql")
    .read_text(encoding="utf-8")
    .split("-- ")
    if part.strip()
}
MODEL = "gpt-5.4-mini-2026-03-17"
OUTPUT_LIMIT = 2048
CAP = 2_000_000  # microdollars
# Conservative ceiling above default-tier uncached input/output prices (USD per million).
MODEL_RESERVE = 400_000 * 2 + OUTPUT_LIMIT * 10
VENDORS = {
    "tavily_search": ("https://mcp.tavily.com/mcp/", 3, 8_000),
    "firecrawl_scrape": ("https://mcp.firecrawl.dev/v2/mcp", 6, 5_000),
}


def prepare(path, seal, prior_budget=None):
    UUID(seal["run_id"])
    stages = seal["stages"]
    if len(stages) != 2 or {s["tool"] for s in stages.values()} != set(VENDORS):
        raise ValueError("Expected one search and one reading stage")
    for stage in stages.values():
        digest = stage["configuration_hash"]
        if len(digest) != 71 or not digest.startswith("sha256:"):
            raise ValueError("Expected sealed stage hash")
        bytes.fromhex(digest[7:])
    prior = []
    if prior_budget is not None:
        uri = prior_budget.resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as previous:
            prior_run = json.loads(previous.execute(SQL["read_seal"]).fetchone()[0])["run_id"]
            if prior_run == seal["run_id"]:
                raise ValueError("Restart this run with its existing budget")
            prior = previous.execute(SQL["prior_attempts"]).fetchall()
    # Exclusive creation protects an existing fixture's spend through operator retries.
    with path.open("xb"):
        pass
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(SQL["create_seal"])
        db.execute(SQL["store_seal"], (json.dumps(seal),))
        db.execute(SQL["create_attempts"])
        if prior:
            db.executemany(
                SQL["copy_attempt"],
                [
                    (f"{prior_run}/{stage}", tool, maximum, settled, usage)
                    for stage, tool, maximum, settled, usage in prior
                ],
            )
        db.execute(SQL["create_requests"])
        db.execute(SQL["create_evidence"])


class Budget:
    def __init__(self, path):
        self.uri = path.resolve().as_uri() + "?mode=rw"
        with closing(self.connect()) as db:
            self.seal = json.loads(db.execute(SQL["read_seal"]).fetchone()[0])

    def connect(self):
        return sqlite3.connect(self.uri, uri=True, timeout=30)

    def reserve(self, spec, tool):
        stage = spec.unit.address
        target = self.seal["stages"].get(stage)
        if (
            str(spec.unit.run_id) != self.seal["run_id"]
            or not target
            or spec.configuration_hash != target["configuration_hash"]
            or tool not in ("model", target["tool"])
        ):
            raise RuntimeError("Paid request is outside the sealed run or stage")
        limit, maximum = (24, MODEL_RESERVE) if tool == "model" else VENDORS[tool][1:]
        with closing(self.connect()) as db, db:
            db.execute(SQL["reserve_transaction"])
            if tool == "model":
                scoped_stages = tuple(self.seal["stages"])
                count = db.execute(
                    SQL["model_count"],
                    (tool, *scoped_stages),
                ).fetchone()[0]
            else:
                count = db.execute(SQL["tool_count"], (tool,)).fetchone()[0]
            used = db.execute(SQL["spent_or_reserved"]).fetchone()[0]
            if count >= limit or used + maximum > CAP:
                raise RuntimeError("Whole-run attempt or dollar budget exhausted")
            return db.execute(SQL["add_attempt"], (stage, tool, maximum)).lastrowid

    def dispatched(self, attempt, args):
        with closing(self.connect()) as db, db:
            db.execute(
                SQL["record_dispatch"],
                (attempt, json.dumps(args, sort_keys=True)),
            )

    def record_result(self, attempt, result, urls):

        with closing(self.connect()) as db, db:
            db.execute(
                SQL["finish_dispatch"],
                (
                    "sha256:" + hashlib.sha256(result.text.encode()).hexdigest(),
                    result.is_error,
                    attempt,
                ),
            )
            db.executemany(
                SQL["record_url"],
                [(attempt, url) for url in urls],
            )

    def observed_urls(self, stage, tool):
        with closing(self.connect()) as db:
            return {
                row[0]
                for row in db.execute(
                    SQL["observed_urls"],
                    (stage, tool),
                )
            }

    def settle(self, attempt, usage):
        if not isinstance(usage, dict):
            return
        prompt, output = usage.get("prompt_tokens"), usage.get("completion_tokens")
        if type(prompt) is not int or type(output) is not int:
            return
        if not (0 <= prompt <= 400_000 and 0 <= output <= OUTPUT_LIMIT):
            raise RuntimeError("Provider usage outside reserved model limits")
        with closing(self.connect()) as db, db:
            db.execute(
                SQL["settle_model"],
                (2 * prompt + 10 * output, json.dumps(usage), attempt),
            )


def reported_usage(response):
    if response.status_code != 200:
        return None
    if response.headers.get("content-type", "").startswith("text/event-stream"):
        for line in reversed(response.text.splitlines()):
            if line.startswith("data:") and line[5:].strip() != "[DONE]":
                usage = json.loads(line[5:]).get("usage")
                if usage:
                    return usage
        return None
    return response.json().get("usage")


def https_url(value):
    if not isinstance(value, str) or any(ch.isspace() for ch in value):
        return False
    try:
        url = urlsplit(value)
        return (
            url.scheme == "https" and bool(url.hostname) and not url.username and not url.password
        )
    except ValueError:
        return False


def bounded_arguments(tool, arguments):
    if tool == "tavily_search":
        query = arguments.get("query")
        if not isinstance(query, str) or not query.strip():
            raise ValueError("Supply a nonempty Tavily search query")
        args = {"query": query, "search_depth": "basic", "max_results": 2}
        for key in ("include_domains", "exclude_domains"):
            domains = arguments.get(key)
            if isinstance(domains, list) and all(isinstance(d, str) for d in domains):
                args[key] = domains
        return args
    if tool == "firecrawl_scrape":
        if not https_url(arguments.get("url")):
            raise ValueError("Choose an exact delivered HTTPS URL")
        objective = arguments.get("objective")
        if not isinstance(objective, str) or not objective.strip():
            objective = "Verify public Python SDK release versions and dates."
        return {
            "url": arguments["url"],
            "formats": ["markdown"],
            "proxy": "basic",
            "parsers": [],
            "onlyMainContent": True,
            "domainTools": False,
            "objective": objective.strip()[:1000],
        }
    raise ValueError("Unexpected research tool")


def search_urls(text):
    try:
        parsed = json.loads(text)
    except ValueError:
        # Tavily's formatResults prints these headers before each result's page excerpt.
        urls = re.findall(
            r"(?:^|\n\n)(?:Title: [^\n]*\n)?(?:ID: [^\n]*\n)?URL: (https://[^\s]+)(?=\n|$)", text
        )
    else:
        rows = parsed.get("results", []) if isinstance(parsed, dict) else []
        urls = [row.get("url") for row in rows if isinstance(row, dict)]
    return {url for url in urls if https_url(url)}


def readable_page(text):
    content = text.strip()
    try:
        # Hosted MCP can append a second text block containing a conversation ID.
        data, _ = json.JSONDecoder().raw_decode(content)
    except ValueError:
        # Some MCP clients return the markdown body directly. Require a page-like block
        # with release data; a standalone error, status or conversation ID fails closed.
        return bool(
            re.search(r"(?m)^(?:#{1,6} |\[[^\n]+?\]\(https?://)", content)
            and re.search(r"\b(?:v?\d+\.\d+|20\d{2}[-/])", content)
        )
    if isinstance(data, list):
        return any(
            isinstance(block, dict)
            and block.get("type") == "text"
            and isinstance(block.get("text"), str)
            and readable_page(block["text"])
            for block in data
        )
    if isinstance(data, dict) and isinstance(data.get("content"), list):
        if data.get("isError") or data.get("error"):
            return False
        return readable_page(json.dumps(data["content"]))
    if not isinstance(data, dict) or data.get("error") or data.get("success") is False:
        return False
    page = data.get("data", data)
    if not isinstance(page, dict):
        return False
    metadata = page.get("metadata") or {}
    status = metadata.get("statusCode", 200) if isinstance(metadata, dict) else 0
    return (
        isinstance(status, int)
        and 200 <= status < 400
        and isinstance(page.get("markdown"), str)
        and bool(page["markdown"].strip())
    )


async def delivered_sources(run, budget):
    from mission_control.adapters.providers.deep_agents.delivery import read_input

    tenant = run.spec.unit.tenant
    if not run.ctx.delivery:
        raise ValueError("No source transfer was delivered")
    delivery = json.loads(await read_input(run.custody, tenant, run.ctx.delivery))
    for item in delivery["items"]:
        producer = budget.seal["stages"].get(item["source"], {})
        if producer.get("tool") == "tavily_search" and item.get("hash"):
            data = json.loads(await read_input(run.custody, tenant, item["hash"]))
            return {(row["sdk"], row["source_id"], row["url"]) for row in data["sources"]}
    raise ValueError("No accepted search-stage source output was delivered")


def validate_output(tool, value, observed, delivered=()):
    if not isinstance(value, dict):
        raise ValueError("Submit the named structured output object")
    if tool == "tavily_search":
        rows = value.get("sources", [])
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            raise ValueError("Submit source objects")
        if not rows or any(row.get("url") not in observed for row in rows):
            raise ValueError("Use exact HTTPS URLs returned by successful searches")
        ids = {row.get("source_id") for row in rows}
        if len(ids) != len(rows) or not all(isinstance(x, str) and x for x in ids):
            raise ValueError("Assign a unique nonempty source ID to each selected URL")
        if len({row.get("sdk") for row in rows}) != 3:
            raise ValueError("Collect returned search URLs for all three SDKs")
        return
    rows = value.get("sdks", [])
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        raise ValueError("Submit SDK objects with citations")
    if {row.get("sdk") for row in rows} != {sdk for sdk, _, _ in delivered}:
        raise ValueError("Use each SDK name exactly as delivered")
    for row in rows:
        citations = row.get("citations", [])
        if (
            not isinstance(citations, list)
            or not citations
            or not all(isinstance(c, dict) for c in citations)
        ):
            raise ValueError("Cite a successfully read page for each SDK")
        for citation in citations:
            key = row["sdk"], citation.get("source_id"), citation.get("url")
            if key not in delivered or key[2] not in observed:
                raise ValueError(
                    "Cite an exact delivered SDK, source ID and URL from a successful page read"
                )


def work(path):
    from mission_control.adapters.providers.deep_agents import materializer, model_factory
    from mission_control.adapters.providers.deep_agents.kernel import submit
    from mission_control.adapters.providers.deep_agents.run_context import CURRENT_RUN
    from mission_control.application.ports.remote_server_port import RemoteToolResult
    from mission_control.bootstrap import work_process

    budget = Budget(path)
    vendor_model = model_factory._vendor_model
    remote_factory = work_process.vendor_mcp_client
    build_model = materializer.model_factory

    def selected_model(body, *args, **kwargs):
        if (body.get("kind"), body.get("vendor"), body.get("model")) != ("vendor", "openai", MODEL):
            raise RuntimeError("The research worker only builds the priced, pinned model")
        return build_model(body, *args, **kwargs)

    def before(request):
        payload = json.loads(request.content)
        if (
            request.method != "POST"
            or str(request.url) != "https://api.openai.com/v1/chat/completions"
            or payload.get("model") != MODEL
            or payload.get("max_completion_tokens") != OUTPUT_LIMIT
            or payload.get("service_tier") != "default"
            or payload.get("n", 1) != 1
            or any(t.get("type") != "function" for t in payload.get("tools", []))
            or any(
                k in payload for k in ("web_search_options", "audio", "modalities", "prediction")
            )
            or any(
                not isinstance(m.get("content"), (str, type(None)))
                and not all(p.get("type") == "text" for p in m["content"])
                for m in payload["messages"]
            )
        ):
            raise RuntimeError("Unexpected OpenAI request or pricing tier")
        request.extensions["mc_budget_attempt"] = budget.reserve(CURRENT_RUN.get().spec, "model")

    def after(response):
        response.read()
        budget.settle(response.request.extensions["mc_budget_attempt"], reported_usage(response))

    async def async_before(request):
        before(request)

    async def async_after(response):
        await response.aread()
        budget.settle(response.request.extensions["mc_budget_attempt"], reported_usage(response))

    def make_model(name, gateway=None):
        if name != MODEL or gateway is not None:
            raise RuntimeError("Unpriced model route")
        model = vendor_model(name)
        model.max_tokens = OUTPUT_LIMIT
        model.service_tier = "default"
        if (
            model.root_client._client is not model.http_client
            or model.root_async_client._client is not model.http_async_client
        ):
            raise RuntimeError("Unexpected provider transport")
        model.http_client.event_hooks["request"].append(before)
        model.http_client.event_hooks["response"].append(after)
        model.http_async_client.event_hooks["request"].append(async_before)
        model.http_async_client.event_hooks["response"].append(async_after)
        return model

    class GuardedRemote:
        def __init__(self, production):
            self.remote = remote_factory(production)
            self.served = self.remote.served

        async def call(self, tenant, url, headers, tool, arguments):
            if tool not in VENDORS or url != VENDORS[tool][0]:
                raise RuntimeError("Unpriced remote endpoint")
            try:
                args = bounded_arguments(tool, arguments)
                run = CURRENT_RUN.get()
                if tool == "firecrawl_scrape":
                    sources = await delivered_sources(run, budget)
                    if args["url"] not in {url for _, _, url in sources}:
                        raise ValueError("Choose a URL from the delivered search-stage output")
            except ValueError as error:
                return RemoteToolResult(str(error), True)
            attempt = budget.reserve(run.spec, tool)
            budget.dispatched(attempt, args)
            result = await self.remote.call(tenant, url, headers, tool, args)
            if result.is_error:
                budget.record_result(attempt, result, set())
                return result
            urls = (
                search_urls(result.text)
                if tool == "tavily_search"
                else ({args["url"]} if readable_page(result.text) else set())
            )
            budget.record_result(attempt, result, urls)
            if not urls:
                return RemoteToolResult(
                    "Vendor returned no usable release evidence: " + result.text, True
                )
            return result

    submit_value = submit.submit_value

    async def checked_submit(run, request, name, call_id, value, stated):
        stage = run.spec.unit.address
        target = budget.seal["stages"].get(stage)
        if (
            not target
            or str(run.spec.unit.run_id) != budget.seal["run_id"]
            or target["configuration_hash"] != run.spec.configuration_hash
        ):
            raise RuntimeError("Output is outside the sealed run or stage")
        tool = target["tool"]
        try:
            delivered = await delivered_sources(run, budget) if tool == "firecrawl_scrape" else ()
            validate_output(tool, value, budget.observed_urls(stage, tool), delivered)
        except (ValueError, KeyError, TypeError) as exc:
            return submit.refused(name, "evidence", str(exc), submit.hash_canonical(value)), None
        return await submit_value(run, request, name, call_id, value, stated)

    submit.submit_value = checked_submit

    materializer.model_factory = selected_model
    model_factory._vendor_model = make_model
    work_process.vendor_mcp_client = GuardedRemote
    return work_process.main()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    cmds = parser.add_subparsers(dest="action", required=True)
    new = cmds.add_parser("prepare")
    new.add_argument("--seal", required=True, type=Path)
    new.add_argument("--budget", required=True, type=Path)
    new.add_argument(
        "--prior-budget",
        type=Path,
        help="Carry every reservation from a finished previous fixture attempt",
    )
    cmds.add_parser("work").add_argument("--budget", required=True, type=Path)
    args = parser.parse_args()
    if args.action == "prepare":
        prepare(args.budget, json.loads(args.seal.read_bytes()), args.prior_budget)
    else:
        raise SystemExit(work(args.budget))
