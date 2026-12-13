"""Drive signed MCP calls through the released binder and a fresh PostgreSQL database."""

import asyncio
import json
import logging
import os
import socket
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

import httpx
import uvicorn
from mcp.server.mcpserver import MCPServer
from starlette.applications import Starlette

from mission_control.adapters.local.clock import SystemClock
from mission_control.adapters.local.import_sources import LocalImportSources
from mission_control.adapters.local.local_issuer_keys import (
    LocalIssuerKeys,
    generate_issuer_key,
    mint_credential,
    public_key_set,
)
from mission_control.adapters.mcp.mcp_server_client import McpServerClient
from mission_control.adapters.postgres.postgres_blob_custody import PostgresBlobCustody
from mission_control.adapters.postgres.postgres_catalog import PostgresCatalog
from mission_control.adapters.postgres.postgres_check_results import PostgresCheckResults
from mission_control.adapters.postgres.postgres_launch_gate import PostgresLaunchGate
from mission_control.adapters.postgres.postgres_principal_reads import PostgresPrincipalReads
from mission_control.adapters.postgres.scope import AsyncpgLoginPool
from mission_control.adapters.postgres.wrappers import functions
from mission_control.application.catalog.catalog_handlers import CatalogHandlers
from mission_control.application.catalog.importing import CatalogImport
from mission_control.application.catalog.items import ItemStore
from mission_control.application.catalog.providers import ProviderCatalog
from mission_control.application.catalog.search import CatalogSearch
from mission_control.application.catalog.seed import SeedLoader
from mission_control.application.domains import DOMAINS
from mission_control.application.edge.operation_dispatcher import OperationDispatcher
from mission_control.application.edge.request_parse import mint_request_id
from mission_control.application.edge.request_verifier import RequestVerifier
from mission_control.application.edge.scoped_principal_grants import ScopedPrincipalGrants
from mission_control.application.edge.show_status import InstallationStatus, StatusSources
from mission_control.application.launch.launch_gate import LaunchGate
from mission_control.application.launch.launch_handlers import LaunchHandlers
from mission_control.application.record.blob_custody import BlobCustody
from mission_control.application.refusals import RefusalFactory
from mission_control.application.system.system_handlers import SystemHandlers
from mission_control.application.workflow.draft_compiler import DraftCompiler, NoWindowComposer
from mission_control.application.workflow.fit import StageFit
from mission_control.application.workflow.hook_routes import HookRoutes
from mission_control.application.workflow.provider_source import read_provider_table
from mission_control.application.workflow.publication import WorkflowPublisher
from mission_control.application.workflow.workflow_composer import WorkflowComposer
from mission_control.application.workflow.workflow_handlers import WorkflowHandlers
from mission_control.application.workflow.world_reader import WorldReader
from mission_control.bootstrap import install
from mission_control.domain.engine.compiler import Compiler, release_registries
from mission_control.domain.engine.expressions.expression_evaluator import CelExpressionEvaluator
from mission_control.domain.engine.scheduler.scheduler import CURRENT_SCHEDULER
from mission_control.domain.launch.launch_types import LaunchSettings
from mission_control.domain.search.provider_table import ProviderTableReader
from mission_control.domain.surface.materialize import materialize
from mission_control.interfaces.http.api_binder import ApiBinder
from mission_control.interfaces.mcp.mcp_binder import McpBinder
from mission_control_db_contract.disposable import disposable_database, replace_database
from mission_control_db_contract.install import install_from

ROOT = Path(__file__).resolve().parents[2]
CONTRACT = ROOT / "packages/mission-control-db-contract"
FIXTURE = ROOT / "tests/tables/compiler/fixtures"


class DirectoryObjects:
    def __init__(self, root):
        self.root = root

    async def put_object(self, key, source, size, media_type):
        path = self.root / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(source)

    async def get_object(self, key):
        return (self.root / key).read_bytes()


@asynccontextmanager
async def listening(app):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            async with asyncio.timeout(15):
                while not server.started:
                    if task.done():
                        await task
                        raise RuntimeError("HTTP server exited before startup")
                    await asyncio.sleep(0.01)
            yield f"http://127.0.0.1:{sock.getsockname()[1]}"
        finally:
            server.should_exit = True
            await task


async def search_cases(call):
    """Paging walks one ordering without repeats; filters and grouping narrow what is counted."""
    scenarios = (
        {"query": ""},
        {"query": "ＳＤＫ release evidence", "kinds": ["schema"]},
        {"query": "release"},
        {"query": "schema:visible@1"},
        {"query": "model call limit", "kinds": ["feature"]},
        {"query": "  ", "families": ["tool"]},
        {"query": "ß🚀"},
    )
    for scenario in scenarios:
        args = {**scenario, "limit": 3}
        seen, total = [], None
        while True:
            page = await call("catalog_find", args)
            total = page["total"] if total is None else total
            assert page["total"] == total
            seen.extend(r["ref"] for r in page["results"])
            for row in page["results"]:
                if "kinds" in scenario:
                    assert row["kind"] in scenario["kinds"], row
                if "families" in scenario:
                    assert row["family"] in scenario["families"], row
            if page["next"] is None:
                break
            args.update(stamp=page["stamp"], after=page["next"])
        assert len(seen) == len(set(seen)) == total, (scenario, seen, total)
    exact = await call("catalog_find", {"query": "schema:visible@1"})
    assert exact["results"][0]["basis"] == "exact ref", exact
    return len(scenarios)


async def walk(connection, objects):
    tenant, owner, coordinator, retriever, sibling = (uuid4() for _ in range(5))
    issuer = "https://fixture.invalid"
    coordinator_operations = [
        "catalog_orient",
        "catalog_find",
        "catalog_describe",
        "workflow_fit",
        "workflow_compose",
        "launch_submit",
        "catalog_show",
        "catalog_list",
    ]
    families = sorted(
        {p.parent.name + ":" + p.stem.split("@")[0] for p in (FIXTURE / "seed_f0").rglob("*.yaml")}
        | {
            "schema:visible",
            "skill:conflict-report",
            "mcp_server:reader",
            "harness_profile:release-worker",
        }
    )
    pool = AsyncpgLoginPool(
        "mc_api",
        replace_database(os.environ["DEV_POSTGRES_URL"], connection.info.dbname),
        role="mc_api",
    )
    admin = AsyncpgLoginPool(
        "mc_admin",
        replace_database(os.environ["DEV_POSTGRES_URL"], connection.info.dbname),
        role="mc_installation",
    )
    try:
        await functions.create_tenant(admin, tenant, "fixture", "catalog")
        other_tenant = uuid4()
        await functions.create_tenant(admin, other_tenant, "fixture", "other")
        await functions.put_principal(admin, owner, tenant, "person", issuer, "owner", None)
        competing = uuid4()

        async def provision(family):
            return await functions.put_scoped_principal(
                admin, competing, tenant, "agent", issuer, "competing", ["catalog_find"], [family]
            )

        attempts = await asyncio.gather(
            provision("schema:first"), provision("schema:second"), return_exceptions=True
        )
        assert attempts.count(competing) == 1, attempts
        assert any("different grants" in str(value) for value in attempts), attempts
        winner = ("schema:first", "schema:second")[attempts.index(competing)]
        assert await provision(winner) == competing
        await functions.put_scoped_principal(
            admin,
            sibling,
            tenant,
            "person",
            issuer,
            "publisher",
            ["catalog_put", "catalog_show"],
            ["schema:private"],
        )
        for principal, name, ops in (
            (coordinator, "coordinator", coordinator_operations),
            (retriever, "retriever", ["catalog_orient", "catalog_find", "catalog_describe"]),
        ):
            await functions.put_scoped_principal(
                admin, principal, tenant, "agent", issuer, name, ops, families
            )
        foreign = await PostgresCatalog(pool).read(other_tenant, coordinator, ["schema:visible@1"])
        assert foreign.resolved["schema:visible@1"] is None and not foreign.items
        table = read_provider_table(ROOT / "src/mission_control/domain/search/table_data")
        port = PostgresCatalog(pool)
        catalog = ItemStore(port, McpServerClient(False), False, owner)
        await SeedLoader(port, False, owner).load(tenant, [FIXTURE / "seed_f0"])
        compiler = Compiler(release_registries(), CelExpressionEvaluator())
        world = WorldReader(compiler, catalog, ProviderTableReader(table))
        world.register_lookup("hooks_per_provider", HookRoutes(table))
        rows = PostgresBlobCustody(pool)
        blobs = BlobCustody(DirectoryObjects(objects), rows, rows)
        draft = DraftCompiler(
            world=world,
            compiler=compiler,
            window_composer=NoWindowComposer(),
            blobs=blobs,
            results=PostgresCheckResults(pool),
            refusals=RefusalFactory(compiler.registries),
        )
        launch_rows = PostgresLaunchGate(pool, compiler.registries)
        gate = LaunchGate(
            draft,
            catalog,
            blobs,
            launch_rows,
            None,
            SystemClock(),
            LaunchSettings("fixture", "http://fixture", "dev", "1.6.7", CURRENT_SCHEDULER),
        )

        async def unused_version() -> str | None:
            raise RuntimeError("the catalog fixture does not probe service health")

        domains = tuple(d for d in DOMAINS if d.name in {"system", "catalog", "launch", "workflow"})
        snapshot = materialize(domains, compiler.registries).snapshot
        status_sources = StatusSources(snapshot, snapshot.release, False, unused_version, {})
        handlers = {
            "system": SystemHandlers(InstallationStatus(status_sources)),
            "catalog": CatalogHandlers(
                items=catalog,
                search=CatalogSearch(port, table, str(table.version)),
                imports=CatalogImport(catalog, LocalImportSources.load(None), False),
                providers=ProviderCatalog(table),
            ),
            "launch": LaunchHandlers(gate),
            "workflow": WorkflowHandlers(
                compiler=compiler,
                composer=WorkflowComposer(compiler=compiler, drafts=draft),
                publisher=WorkflowPublisher(
                    launch_views=launch_rows,
                    blobs=blobs,
                    items=catalog,
                    registries=compiler.registries,
                ),
                stage_fit=StageFit(
                    world=world, compiler=compiler, table=table, refusals=draft.refusals
                ),
            ),
        }
        bound_operations = materialize(
            domains,
            compiler.registries,
            handlers,
        )
        key = generate_issuer_key()
        key_path = objects / "reissue-key.json"
        key_path.write_text(json.dumps(key))
        settings = install.ProcessSettings(
            "installer",
            {
                "MC_DATABASE_URL_ADMIN": replace_database(
                    os.environ["DEV_POSTGRES_URL"], connection.info.dbname
                ),
                "MC_ISSUER_KEY_FILE": str(key_path),
                "MC_ISSUER": issuer,
                "MC_INSTALLATION": "fixture",
                "MC_API_URL": "http://fixture",
            },
        )
        seed = install.SeedFile("fixture", tenant, "fixture", "catalog", owner, "owner")
        profile = objects / "reissue-profile.json"
        keys = LocalIssuerKeys(public_key_set(key), issuer)
        with patch.object(install, "profile_path", return_value=profile):
            for grant in ((["catalog_find"], ["schema:first"]), None):
                await install.mint_agent(settings, seed, "reissue", grant)
                credential = json.loads(profile.read_text())["token"]
                now = datetime.now(UTC)
                assert (
                    keys.verify(credential, now + timedelta(minutes=29)).subject == "agent:reissue"
                )
                assert keys.verify(credential, now + timedelta(minutes=30)).reason == "expired"
        grants = ScopedPrincipalGrants()
        verifier = RequestVerifier(
            LocalIssuerKeys(public_key_set(key), issuer),
            PostgresPrincipalReads(pool),
            grants,
            SystemClock(),
        )
        dispatcher = OperationDispatcher(bound_operations, verifier, {}, (grants,))
        server = Starlette(
            routes=[
                *McpBinder(dispatcher, bound_operations).routes(),
                *ApiBinder(dispatcher, bound_operations).routes(),
            ]
        )

        def token(name):
            return mint_credential(
                key,
                issuer,
                name,
                datetime.now(UTC),
                timedelta(minutes=5),
                (issuer, "owner") if name in ("coordinator", "retriever") else None,
            )

        reader = MCPServer("catalog-test-reader")
        logging.getLogger("httpx").setLevel(logging.WARNING)

        @reader.tool()
        def lookup(collection: str) -> str:
            """Read release evidence with its source identifiers."""
            return collection

        @reader.tool()
        def unlisted() -> str:
            """A served tool the publisher did not allow in this item."""
            return "unlisted"

        async with (
            listening(server) as origin,
            listening(reader.streamable_http_app(stateless_http=True)) as remote,
            httpx.AsyncClient(base_url=origin) as client,
        ):

            async def rpc(method, params, name="coordinator"):
                result = await client.post(
                    "/mcp",
                    json={"id": 1, "jsonrpc": "2.0", "method": method, "params": params},
                    headers={"authorization": "Bearer " + token(name)},
                )
                result.raise_for_status()
                return result.json()["result"]

            async def call(operation, args=None, name="coordinator", refused=False):
                result = await rpc("tools/call", {"name": operation, "arguments": args or {}}, name)
                wire = result["structuredContent"]
                assert result["isError"] == refused, wire
                return wire["refusals" if refused else "reply"]

            async def publish(item, name):
                document = json.dumps(
                    {
                        "ref": f"schema:{item}@1",
                        "body": {
                            "document": {
                                "type": "string",
                                "title": "SDK release evidence",
                                "description": "SDK releases",
                            }
                        },
                    }
                )
                return await call("catalog_put", {"document": document}, name)

            await rpc("initialize", {})
            listed = sorted(tool["name"] for tool in (await rpc("tools/list", {}))["tools"])
            assert listed == sorted(coordinator_operations), listed
            await publish("visible", "owner")
            fixtures = ROOT / "tests/acceptance/data/08_agent_configuration/sdk_research/items"
            for ref in ("skill/conflict-report@1", "harness_profile/release-worker@1"):
                source = (fixtures / (ref + ".yaml")).read_text()
                if ref.startswith("harness_profile/"):
                    source += (
                        "\n  - key: tool_call_limit\n    params: {tool_name: lookup, run_limit: 2}"
                        "\n  - key: tool_call_limit\n    params:"
                        " {tool_name: second, run_limit: 1}\n"
                    )
                await call("catalog_put", {"document": source}, "owner")
            document = {
                "ref": "mcp_server:reader@1",
                "body": {"transport": "http", "url": remote + "/mcp", "tools": ["lookup"]},
            }
            await call("catalog_put", {"document": json.dumps(document)}, "owner")
            features = await call(
                "catalog_find", {"query": "tool_call_limit", "kinds": ["feature"]}
            )
            limits = [
                x
                for x in features["results"]
                if x["ref"].startswith("harness_profile:")
                and x["ref"].endswith("#feature/tool_call_limit")
            ]
            assert len(limits) == 1, features
            grouped = await call(
                "catalog_describe", {"ref": limits[0]["ref"], "stamp": features["stamp"]}
            )
            assert [x["params"]["tool_name"] for x in json.loads(grouped["body"])] == [
                "lookup",
                "second",
            ]
            unlisted = "mcp_server:reader@1#tool/unlisted"
            # Every served tool is found; one off the pin's allowlist says so (owner, 2026-12-09).
            excluded = await call("catalog_find", {"query": "unlisted", "kinds": ["tool"]})
            assert [r["ref"] for r in excluded["results"]] == [unlisted], excluded
            opened = await call("catalog_describe", {"ref": unlisted, "stamp": excluded["stamp"]})
            assert opened["component"]["facets"]["enabled"] is False, opened
            inspected = {}
            for query, kind in (
                ("release evidence", "tool"),
                ("model call limit", "feature"),
                ("reconcile conflicting claims", "skill"),
            ):
                matches = await call("catalog_find", {"query": query, "kinds": [kind]})
                selected = matches["results"][0]["ref"]
                detail = await call(
                    "catalog_describe", {"ref": selected, "stamp": matches["stamp"]}
                )
                inspected[kind] = detail["component"]
                if kind == "tool":
                    assert detail["component"]["definitions_hash"]
                    assert "collection:" in detail["body"], detail

            manifest = (FIXTURE / "manifests/f0.yaml").read_text()
            fit_args = {"manifest": manifest, "stage": "/workflow/stages/scan"}
            fit_before_private = await call("workflow_fit", fit_args)
            manifest_hidden = manifest.replace("schema:sdk-list@1", "schema:private@1")
            hidden_fit = await call("workflow_fit", {**fit_args, "manifest": manifest_hidden})
            before = await call("catalog_orient")
            ranked = await call("catalog_find", {"query": "SDK release evidence"})
            assert ranked["results"][0]["ref"] == "schema:visible@1", ranked
            await publish("private", "publisher")
            parity_cases = await search_cases(call)
            assert before == await call("catalog_orient")
            assert fit_before_private == await call("workflow_fit", fit_args)
            assert hidden_fit == await call(
                "workflow_fit", {**fit_args, "manifest": manifest_hidden}
            )
            assert ranked == await call("catalog_find", {"query": "SDK release evidence"})
            opened = await call(
                "catalog_describe", {"ref": "schema:visible@1", "stamp": before["stamp"]}
            )
            assert opened["component"]["hash"]
            for unknown in ("private", "absent"):
                for operation, args in (
                    ("catalog_show", {}),
                    ("catalog_describe", {"stamp": before["stamp"]}),
                ):
                    denial = await call(
                        operation, {**args, "ref": f"schema:{unknown}@1"}, refused=True
                    )
                    assert denial[0]["code"] == "ITEM_NOT_FOUND"
            assert all("private" not in row["ref"] for row in (await call("catalog_list"))["lines"])
            manifest = (FIXTURE / "manifests/f0.yaml").read_text()
            fit = await call(
                "workflow_fit", {"manifest": manifest, "stage": "/workflow/stages/scan"}
            )
            assert any(line["outcome"] == "fits" for line in fit["lines"]), fit
            composed = await call("workflow_compose", {"manifest": manifest})
            assert composed["outcome"] == "passed", composed
            checked = composed["check"]
            assert checked["lock"], checked
            params = {
                "manifest": manifest,
                "workflow_id": checked["workflow_id"],
                "lock_hash": checked["lock"]["hash"],
                "inputs": {"topic": "SDK releases"},
            }
            denied = await call("launch_submit", params, "retriever", refused=True)
            assert denied[0]["code"] == "KIND_NOT_ALLOWED", denied
            approval_denied = await call("launch_approve", {}, refused=True)
            assert approval_denied[0]["code"] == "OPERATION_UNKNOWN"
            direct = await client.post(
                "/v1/acts/launch_approve",
                json={},
                headers={"authorization": "Bearer " + token("coordinator")},
            )
            assert direct.status_code == 403
            assert direct.json()["refusals"][0]["code"] == "PERSON_ONLY"
            params["request_id"] = mint_request_id()
            sealed = await call("launch_submit", params)
            assert sealed["approval_state"] == "pending"
            assert sealed["changed"] == []
            replay = await call("launch_submit", params)
            assert replay == sealed
            print(
                json.dumps(
                    {
                        "listed": listed,
                        "search_cases": parity_cases,
                        "stamp": before["stamp"],
                        "visible": ranked["total"],
                        "selection": opened["component"],
                        "fit": fit["lines"],
                        "inspected": inspected,
                        "scoped_caller": str(coordinator),
                        "workflow": checked["workflow_id"],
                        "lock": checked["lock"]["hash"],
                        "run": sealed["run_id"],
                        "approval": sealed["approval_state"],
                    },
                    indent=2,
                )
            )
    finally:
        await pool.close()
        await admin.close()


if __name__ == "__main__":
    if not os.environ.get("DEV_POSTGRES_URL"):
        raise SystemExit("DEV_POSTGRES_URL must point to a disposable PostgreSQL cluster")
    with disposable_database(CONTRACT) as connection, TemporaryDirectory() as temporary:
        install_from(connection, {}, CONTRACT / "generated", "1.6.7")
        asyncio.run(walk(connection, Path(temporary)))
