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

from mission_control.adapters.local.local_issuer_keys import (
    LocalIssuerKeys,
    generate_issuer_key,
    mint_credential,
    public_key_set,
)
from mission_control.adapters.mcp.mcp_server_client import McpServerClient
from mission_control.adapters.postgres.postgres_blob_custody import PostgresBlobCustody
from mission_control.application.authoring.provider_source import read_provider_table
from mission_control.application.edge.request_parse import mint_request_id
from mission_control.application.record.blob_custody import BlobCustody
from mission_control.bootstrap import api_process as api
from mission_control.bootstrap import install
from mission_control.domain.catalog.catalog_items import ITEM_KINDS
from mission_control.domain.catalog.component_discovery import components
from mission_control.domain.catalog.component_discovery import ranked as offline_ranked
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


async def compare_offline(catalog, tenant, principal, call):
    rows = []
    for kind in ITEM_KINDS:
        rows.extend(await catalog.items_of_kind(tenant, principal, kind))
    entries = components(rows)
    scenarios = (
        ("", None, None),
        ("ＳＤＫ release evidence", "schema", None),
        ("release", None, None),
        ("schema:visible@1", None, None),
        ("provider:deep_agents@0.7.43", "feature", "PROVIDER deep_agents 0.7.43"),
        ("  ", "tool", None),
        ("ß🚀", None, None),
    )
    for query, kind, provider in scenarios:
        expected = offline_ranked(entries, query, kind, provider)
        args = {"query": query, "limit": 3}
        if kind is not None:
            args["kind"] = kind
        if provider is not None:
            args["provider"] = provider
        matches = []
        while True:
            page = await call("find", args)
            assert page["total"] == len(expected)
            matches.extend(
                (r["ref"], r["basis"], r["hash"], r["definitions_hash"]) for r in page["results"]
            )
            if page["next"] is None:
                break
            assert page["next"] != args.get("after")
            args.update(stamp=page["stamp"], after=page["next"])
        assert matches == [(r.ref, b, r.hash, r.definitions_hash) for r, b in expected]
    return len(scenarios)


async def walk(connection, objects):
    tenant, owner, coordinator, retriever, sibling = (uuid4() for _ in range(5))
    issuer = "https://fixture.invalid"
    operations = ["orient", "find", "describe", "fit", "check", "submit", "show_item", "list_items"]
    families = sorted(
        {p.parent.name + ":" + p.stem.split("@")[0] for p in (FIXTURE / "seed_f0").rglob("*.yaml")}
        | {
            "schema:visible",
            "skill:conflict-report",
            "mcp_server:reader",
            "harness_profile:release-worker",
        }
    )
    pool = api.AsyncpgLoginPool(
        "mc_api",
        replace_database(os.environ["DEV_POSTGRES_URL"], connection.info.dbname),
        role="mc_api",
    )
    admin = api.AsyncpgLoginPool(
        "mc_admin",
        replace_database(os.environ["DEV_POSTGRES_URL"], connection.info.dbname),
        role="mc_installation",
    )
    try:
        await api.functions.create_tenant(admin, tenant, "fixture", "catalog")
        other_tenant = uuid4()
        await api.functions.create_tenant(admin, other_tenant, "fixture", "other")
        await api.functions.put_principal(admin, owner, tenant, "person", issuer, "owner", None)
        competing = uuid4()

        async def provision(family):
            return await api.functions.put_scoped_principal(
                admin, competing, tenant, "agent", issuer, "competing", ["find"], [family]
            )

        attempts = await asyncio.gather(
            provision("schema:first"), provision("schema:second"), return_exceptions=True
        )
        assert attempts.count(competing) == 1, attempts
        assert any("different grants" in str(value) for value in attempts), attempts
        winner = ("schema:first", "schema:second")[attempts.index(competing)]
        assert await provision(winner) == competing
        await api.functions.put_scoped_principal(
            admin,
            sibling,
            tenant,
            "person",
            issuer,
            "publisher",
            ["put_item", "show_item"],
            ["schema:private"],
        )
        for principal, name, ops in (
            (coordinator, "coordinator", operations),
            (retriever, "retriever", ["orient", "find", "describe"]),
        ):
            await api.functions.put_scoped_principal(
                admin, principal, tenant, "agent", issuer, name, ops, families
            )
        foreign = await api.PostgresCatalog(pool).read(
            other_tenant, coordinator, ["schema:visible@1"]
        )
        assert foreign.resolved["schema:visible@1"] is None and not foreign.items
        catalog = api.Catalog(api.PostgresCatalog(pool), McpServerClient(False), False, owner)
        await catalog.load_shipped(tenant, [FIXTURE / "seed_f0"])
        compiler = api.Compiler(api.release_registries(), api.CelExpressionEvaluator())
        table = read_provider_table(ROOT / "src/mission_control/domain/search/table_data")
        world = api.WorldReader(compiler, catalog, api.ProviderTableReader(table))
        world.register_lookup("hooks_per_provider", api.HookRoutes(table))
        rows = PostgresBlobCustody(pool)
        blobs = BlobCustody(DirectoryObjects(objects), rows, rows)
        draft = api.DraftCheck(
            world, compiler, api.NoWindowComposer(), blobs, api.PostgresCheckResults(pool)
        )
        gate = api.LaunchGate(
            draft,
            catalog,
            blobs,
            api.PostgresLaunchGate(pool, compiler.registries),
            None,
            api.SystemClock(),
            api.LaunchSettings("fixture", "http://fixture", "dev", "1.1.5", api.CURRENT_SCHEDULER),
        )
        entries = (
            *api.catalog_operations(catalog, str(table.version)),
            api.fit_entry(world, compiler, table),
            *api.make_authoring_operations(draft),
            *api.make_launch_operations(gate),
        )
        registry, snapshot = api.compose_registry(lambda: None, entries, compiler.registries)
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
            for grant in ((["find"], ["schema:first"]), None):
                await install.mint_agent(settings, seed, "reissue", grant)
                credential = json.loads(profile.read_text())["token"]
                now = datetime.now(UTC)
                assert (
                    keys.verify(credential, now + timedelta(minutes=29)).subject == "agent:reissue"
                )
                assert keys.verify(credential, now + timedelta(minutes=30)).reason == "expired"
        grants = api.ScopedPrincipalGrants()
        verifier = api.RequestVerifier(
            LocalIssuerKeys(public_key_set(key), issuer),
            api.PostgresPrincipalReads(pool),
            grants,
            api.SystemClock(),
        )
        dispatcher = api.OperationDispatcher(registry, verifier, snapshot, {}, (grants,))
        server = Starlette(
            routes=[
                *api.McpBinder(dispatcher, snapshot).routes(),
                *api.ApiBinder(dispatcher, snapshot).routes(),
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
                return await call("put_item", {"document": document}, name)

            await rpc("initialize", {})
            listed = sorted(tool["name"] for tool in (await rpc("tools/list", {}))["tools"])
            assert listed == sorted(operations), listed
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
                await call("put_item", {"document": source}, "owner")
            document = {
                "ref": "mcp_server:reader@1",
                "body": {"transport": "http", "url": remote + "/mcp", "tools": ["lookup"]},
            }
            await call("put_item", {"document": json.dumps(document)}, "owner")
            features = await call("find", {"query": "tool_call_limit", "kind": "feature"})
            limits = [
                x for x in features["results"] if x["ref"].endswith("#feature/tool_call_limit")
            ]
            assert len(limits) == 1
            grouped = await call("describe", {"ref": limits[0]["ref"], "stamp": features["stamp"]})
            assert [x["params"]["tool_name"] for x in json.loads(grouped["body"])] == [
                "lookup",
                "second",
            ]
            unlisted = "mcp_server:reader@1#tool/unlisted"
            excluded = await call("find", {"query": "unlisted", "kind": "tool"})
            assert excluded["total"] == 0
            refused = await call(
                "describe", {"ref": unlisted, "stamp": excluded["stamp"]}, refused=True
            )
            assert refused[0]["code"] == "ITEM_NOT_FOUND"
            inspected = {}
            for query, kind in (
                ("release evidence", "tool"),
                ("model call limit", "feature"),
                ("reconcile conflicting claims", "skill"),
            ):
                matches = await call("find", {"query": query, "kind": kind})
                selected = matches["results"][0]["ref"]
                detail = await call("describe", {"ref": selected, "stamp": matches["stamp"]})
                inspected[kind] = detail["component"]
                if kind == "tool":
                    assert detail["component"]["definitions_hash"]
                    assert "collection" in json.loads(detail["body"])["input_schema"]["properties"]

            manifest = (FIXTURE / "manifests/f0.yaml").read_text()
            fit_args = {"manifest": manifest, "stage": "/workflow/stages/scan"}
            fit_before_private = await call("fit", fit_args)
            manifest_hidden = manifest.replace("schema:sdk-list@1", "schema:private@1")
            hidden_fit = await call("fit", {**fit_args, "manifest": manifest_hidden})
            before = await call("orient")
            ranked = await call("find", {"query": "SDK release evidence"})
            assert ranked["results"][0]["ref"] == "schema:visible@1", ranked
            await publish("private", "publisher")
            parity_cases = await compare_offline(catalog, tenant, coordinator, call)
            assert before == await call("orient")
            assert fit_before_private == await call("fit", fit_args)
            assert hidden_fit == await call("fit", {**fit_args, "manifest": manifest_hidden})
            assert ranked == await call("find", {"query": "SDK release evidence"})
            opened = await call("describe", {"ref": "schema:visible@1", "stamp": before["stamp"]})
            assert opened["component"]["hash"]
            for unknown in ("private", "absent"):
                for operation, args in (
                    ("show_item", {}),
                    ("describe", {"stamp": before["stamp"]}),
                ):
                    denial = await call(
                        operation, {**args, "ref": f"schema:{unknown}@1"}, refused=True
                    )
                    assert denial[0]["code"] == "ITEM_NOT_FOUND"
            assert all("private" not in row["ref"] for row in (await call("list_items"))["lines"])
            manifest = (FIXTURE / "manifests/f0.yaml").read_text()
            fit = await call("fit", {"manifest": manifest, "stage": "/workflow/stages/scan"})
            assert any(line["outcome"] == "fits" for line in fit["lines"]), fit
            checked = await call("check", {"manifest": manifest})
            assert checked["lock"], checked
            params = {
                "manifest": manifest,
                "workflow_id": checked["workflow_id"],
                "lock_hash": checked["lock"]["hash"],
                "inputs": {"topic": "SDK releases"},
            }
            denied = await call("submit", params, "retriever", refused=True)
            assert denied[0]["code"] == "KIND_NOT_ALLOWED", denied
            approval_denied = await call("approve", {}, refused=True)
            assert approval_denied[0]["code"] == "OPERATION_UNKNOWN"
            direct = await client.post(
                "/v1/acts/approve",
                json={},
                headers={"authorization": "Bearer " + token("coordinator")},
            )
            assert direct.status_code == 403
            assert direct.json()["refusals"][0]["code"] == "PERSON_ONLY"
            params["request_id"] = mint_request_id()
            sealed = await call("submit", params)
            assert sealed["approval_state"] == "pending"
            assert sealed["changed"] == []
            replay = await call("submit", params)
            assert replay == sealed
            print(
                json.dumps(
                    {
                        "listed": listed,
                        "offline_parity_cases": parity_cases,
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
        install_from(connection, {}, CONTRACT / "generated", "1.1.5")
        asyncio.run(walk(connection, Path(temporary)))
