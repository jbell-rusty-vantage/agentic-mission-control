"""08 section 18.3. Catalog operations through the real surfaces and PostgreSQL."""

import asyncio
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import monotonic, sleep
from uuid import UUID, uuid4, uuid5

import pytest
import yaml
from tests.acceptance.launch_walk import install
from tests.acceptance.test_01_architecture import ROOT, missionctl, read_env, run_dev, stack_module
from tests.acceptance.test_03_manifest_and_compiler import F0, FIXTURES, restart
from tests.acceptance.test_04_launch import database

from mission_control.adapters.mcp.mcp_server_client import McpServerClient
from mission_control.domain.agents.remote_definitions import ProbeFailed
from mission_control.domain.surface.edge_types import TenantId
from mission_control_db_contract.disposable import find_generated_folder

CRITERIA = (
    "AC-1",
    "AC-2",
    "AC-3",
    "AC-4",
    "AC-5",
    "AC-6",
    "AC-7",
    "AC-8",
    "AC-9",
    "AC-10",
    "AC-11",
    "AC-12",
)
DATA = ROOT / "tests/acceptance/data/08_agent_configuration"


def command(*args, refused=False):
    result = missionctl(*map(str, args), "--json")
    assert (result.returncode != 0) == refused, (result.stdout, result.stderr)
    envelope = json.loads(result.stdout)
    if refused:
        (refusal,) = envelope["refusals"]
        return refusal
    return envelope["reply"]


def put(path):
    return command("put_item", DATA / "items" / path)


def shown(ref):
    return command("show_item", "--ref", ref)


def test_ac_1_shipped_items_and_startup_refusals():
    fresh = run_dev("up", "--fresh")
    assert fresh.returncode == 0, fresh.stderr
    page = command("list_items", "--limit", 25)
    expected = {
        "schema:text@1",
        "schema:finding-row@1",
        "model:default@1",
        "provider:deep_agents@0.7.43",
        "transfer_profile:standard@1",
        "contract_profile:report@1",
        "contract_profile:dataset@1",
        "contract_profile:finding-rows@1",
        "contract_profile:file-bundle@1",
    }
    assert {r["ref"] for r in page["lines"]} == expected
    assert page["returned"] == 9 and page["more"] is False
    assert all(r["state"] == "active" and r["admitted"] and r["newest"] for r in page["lines"])
    generation = shown("schema:text@1")["generation"]
    restart()
    assert shown("schema:text@1")["generation"] == generation
    log = find_generated_folder(ROOT) / "logs/api.log"
    bind = read_env()["MC_API_BIND"]
    stack = stack_module()
    try:
        for seed, reason, options in [
            ("seed_bad", "not_yaml", []),
            ("seed_production", "seed_in_production", ["--set", "MC_PRODUCTION=true"]),
        ]:
            offset = log.stat().st_size
            with ThreadPoolExecutor(max_workers=1) as executor:
                restarting = executor.submit(
                    run_dev, "restart", "api", *options, "--set", f"MC_SEED_DIR={DATA / seed}"
                )
                stopped = False
                while not restarting.done():
                    answering = stack.is_health_answering(bind)
                    if stopped:
                        assert not answering
                    stopped |= not answering
                    sleep(0.05)
                failed = restarting.result()
            assert failed.returncode != 0
            assert not stack.is_health_answering(bind)
            with log.open("rb") as stream:
                stream.seek(offset)
                envelopes = [
                    json.loads(line)
                    for line in stream
                    if line.startswith(b"{") and b'"refusals"' in line
                ]
            (envelope,) = envelopes
            (refusal,) = envelope["refusals"]
            assert (refusal["code"], refusal["reason"]) == ("CATALOG_SEED_INVALID", reason)
            if seed == "seed_bad":
                assert "schema/bad@1.yaml" in json.dumps(refusal).replace("\\\\", "/")
    finally:
        restart()
    assert shown("schema:text@1")["generation"] == generation


def test_ac_2_put_show_repeat_and_refuse():
    for path in [
        "instruction_part/ac-brief@1.yaml",
        "skill/ac-notes@1.yaml",
        "hook/protect@1.yaml",
        "harness_profile/ac-harness@1.yaml",
        "agent_profile/ac-agent@1.yaml",
    ]:
        saved = put(path)
        assert saved["created"] is True
        row = shown(saved["ref"])
        assert row["state"] == "active" and row["admitted"] and row["runnable"]
        assert row["hash"] == saved["hash"]
    before = shown("skill:ac-notes@1")
    repeat = put("skill/ac-notes@1.yaml")
    assert not repeat["created"] and repeat["hash"] == before["hash"]
    assert repeat["generation"] == before["generation"]
    for path, code, reason in [
        ("ac-notes-other-body.yaml", "ITEM_VERSION_EXISTS", None),
        ("provider.yaml", "KIND_NOT_AUTHORED", "shipped_only"),
        ("unknown-key.yaml", "ITEM_BODY_INVALID", "schema"),
    ]:
        refusal = command("put_item", DATA / "refused" / path, refused=True)
        assert refusal["code"] == code
        if reason:
            assert refusal["reason"] == reason
        if code == "ITEM_BODY_INVALID":
            assert refusal["where"] == "/colour"


def test_ac_6_retired_capability_and_latest():
    put("model/ac-proof@1.yaml")
    put("skill/ac-old@1.yaml")
    manifest = DATA / "manifests/ac6.yaml"
    checked = command("check", manifest)
    assert checked["outcome"] == "passed"
    retired = command("retire_item", "--ref", "skill:ac-old@1")
    assert retired["changed"] and retired["state"] == "retired"
    refused = command(
        "submit",
        manifest,
        "--workflow-id",
        checked["workflow_id"],
        "--lock-hash",
        checked["lock"]["hash"],
        refused=True,
    )
    assert refused["code"] == "CATALOG_MOVED" and "skill:ac-old@1" in json.dumps(refused)
    checked = command("check", manifest)
    assert "NAME_RETIRED" in {r["code"] for r in checked["refusals"]}
    put("skill/ac-old@2.yaml")
    latest = command("check", DATA / "manifests/ac6-latest.yaml")
    assert latest["outcome"] == "passed"
    with database(read_env()) as connection:
        (entries,) = connection.execute(
            "SELECT entries FROM mission_control.lock WHERE hash=%s", (latest["lock"]["hash"],)
        ).fetchone()
    assert any(
        entry["written"] == "skill:ac-old@latest" and entry["exact"] == "skill:ac-old@2"
        for entry in entries.values()
    )


def test_ac_7_f0_and_development_seed_replacement():
    restart(FIXTURES / "seed_f0")
    try:
        sent = run_dev("send", str(F0), "--input", "topic=agent SDKs")
        assert sent.returncode == 0, sent.stderr
        run = json.loads(sent.stdout)["run_id"]
        watched = run_dev("watch", run, "--timeout", "120")
        assert watched.returncode == 0, watched.stderr
        view = command("show_run", "--run-id", run)
        assert view["result"] == "completed" and view["accepted"]
        units = command("list_units", "--run-id", run)["units"]
        assert [(u["address"], u["status"]) for u in units] == [
            ("scan", "accepted"),
            ("summarize", "accepted"),
        ]
        first = shown("model:default@1")
        restart(ROOT / "tests/acceptance/data/05-engine/ac-1")
        second = shown("model:default@1")
        assert second["hash"] != first["hash"] and int(second["generation"]) > int(
            first["generation"]
        )
    finally:
        restart()


def test_ac_8_catalog_database_functions():
    from tests.acceptance.catalog_contract_walk import run_contract_walk

    run_contract_walk(read_env())


@pytest.fixture
def fixture_server(tmp_path):
    switch = tmp_path / "extra_tool.on"
    script = ROOT / "tests/conformance/fixtures/mcp_fixture_server.py"
    with subprocess.Popen(
        [sys.executable, "-I", str(script), "--port", "8791", "--switch", str(switch)]
    ) as process:
        try:
            deadline = monotonic() + 10
            while monotonic() < deadline:
                assert process.poll() is None
                try:
                    tools = asyncio.run(
                        asyncio.wait_for(
                            McpServerClient(False).served(
                                TenantId(UUID(int=0)), "http://127.0.0.1:8791/mcp", {}
                            ),
                            max(0, deadline - monotonic()),
                        )
                    )
                    assert [tool.name for tool in tools] == ["lookup"]
                    break
                except ProbeFailed:
                    sleep(0.1)
            else:
                pytest.fail("MCP fixture did not serve its first listing")
            yield switch
        finally:
            process.terminate()
            process.wait(timeout=10)


def test_ac_9_concurrent_puts_and_generation(fixture_server):
    from tests.acceptance.catalog_contract_walk import run_concurrent_puts

    env = read_env()
    run_concurrent_puts(env)
    minted = install("--mint", "--agent", "catalog-ac9")
    assert minted.returncode == 0, minted.stderr
    agent_profile = f"{env['MC_INSTALLATION']}-catalog-ac9"
    ids = {
        name: uuid4().hex
        for name in ("put_item", "retire_item", "approve_definitions", "revoke_item")
    }
    discovered = put("mcp_server/fixture@1.yaml")
    assert discovered["created"] and shown(discovered["ref"])["tools"] == ["lookup"]
    generation = int(discovered["generation"])
    path, ref = "mcp_server/ac9@1.yaml", "mcp_server:ac9@1"
    for reply, delta in [
        (
            command(
                "put_item",
                DATA / "items" / path,
                "--profile",
                agent_profile,
                "--request-id",
                ids["put_item"],
            ),
            1,
        ),
        (put(path), 0),
        (command("retire_item", "--ref", ref, "--request-id", ids["retire_item"]), 1),
        (command("retire_item", "--ref", ref), 0),
    ]:
        generation += delta
        assert int(reply["generation"]) == generation
    fixture_server.touch()
    approved = command(
        "approve_definitions", "--ref", ref, "--request-id", ids["approve_definitions"]
    )
    assert approved["changed"] and int(approved["generation"]) == generation + 1
    row = shown(ref)
    assert row["tools"] == ["lookup", "lookup_more"]
    again = command("approve_definitions", "--ref", ref)
    assert not again["changed"] and again["generation"] == row["generation"]

    revoked = command("revoke_item", "--ref", ref, "--request-id", ids["revoke_item"])
    assert revoked["changed"] and int(revoked["generation"]) == int(row["generation"]) + 1
    assert not command("revoke_item", "--ref", ref, "--request-id", ids["revoke_item"])["changed"]
    assert_catalog_audit(env, ref, ids)


def assert_catalog_audit(env, ref, ids):
    installation = yaml.safe_load(Path(env["MC_INSTALLATION_FILE"]).read_bytes())
    tenant = UUID(installation["tenant"]["id"])
    owner = UUID(installation["owner"]["principal"])
    agent = uuid5(tenant, "agent:catalog-ac9")
    with database(env) as conn:
        rows = conn.execute(
            "SELECT tenant_id, id, operation, request_id, subject_id, actor_chain, "
            "authority, outcome "
            "FROM mission_control.audit_row WHERE inputs->>'ref'=%s ORDER BY at",
            (ref,),
        ).fetchall()
    outcomes = ("item_put", "item_retired", "definitions_approved", "item_revoked")
    assert len(rows) == len(ids)
    for row, (operation, request_id), outcome in zip(rows, ids.items(), outcomes, strict=True):
        actor = (
            {"kind": "agent", "principal": str(agent)}
            if operation == "put_item"
            else {"kind": "person", "principal": str(owner)}
        )
        assert row == (
            tenant,
            uuid5(tenant, f"audit/{operation}/{request_id}"),
            operation,
            request_id,
            owner,
            [actor],
            {"grant": "owner"},
            outcome,
        )
