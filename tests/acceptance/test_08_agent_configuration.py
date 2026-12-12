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
from tests.acceptance.test_01_architecture import (
    ROOT,
    held_contract_version,
    missionctl,
    read_env,
    run_dev,
    stack_module,
)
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
    "AC-10",  # MCB-28: a named secret in a remote MCP header.
    "AC-11",  # MCB-29: a before_shell hook refuses a real backend command.
    "AC-12",  # MCB-36: only an item publisher or the owner may retire it.
)
DATA = ROOT / "tests/acceptance/data/08_agent_configuration"


@pytest.fixture(scope="module", autouse=True)
def own_database():
    """This walk puts and seeds its own items as the owner, re-activating its stand-ins, and its
    AC-1 needs a fresh stack. On a shared database (a plane such as aieng-local) that fills the
    owner's working catalog, and retiring the items afterwards breaks the next walk (a put never
    re-activates a version). Walk it on the stack's own database or a disposable stack
    (2026-12-10, FV-D268)."""
    target = read_env().get("DEV_DATABASE_TARGET", "stack")
    if target != "stack":
        pytest.skip(f"the stack is on the shared database {target}; walk 08 on its own database")


def command(*args, refused=False):
    result = missionctl(*map(str, args), "--json")
    assert (result.returncode != 0) == refused, (result.stdout, result.stderr)
    envelope = json.loads(result.stdout)
    if refused:
        (refusal,) = envelope["refusals"]
        return refusal
    return envelope["reply"]


def compose_check(manifest):
    """The catalog check `workflow_compose` ran, for a manifest offline validation passes."""
    composed = command("workflow", "compose", manifest)
    assert composed["check"] is not None, composed
    return composed["check"]


def put(path):
    return command("catalog", "put", DATA / "items" / path)


def shown(ref):
    return command("catalog", "show", "--ref", ref)


def test_ac_1_shipped_items_and_startup_refusals():
    # `./dev up --fresh` refuses on a shared database (its object storage holds the plane's
    # blobs); the module fixture keeps this walk on the stack's own database.
    fresh = run_dev("up", "--fresh")
    assert fresh.returncode == 0, fresh.stderr
    page = command("catalog", "list", "--limit", 25)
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
    assert page["page"]["returned"] == 9 and page["page"]["more"] is False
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
        refusal = command("catalog", "put", DATA / "refused" / path, refused=True)
        assert refusal["code"] == code
        if reason:
            assert refusal["reason"] == reason
        if code == "ITEM_BODY_INVALID":
            assert refusal["where"] == "/colour"


def seed_ac3():
    for path in (
        "instruction_part/ac-brief@1.yaml",
        "skill/ac-notes@1.yaml",
        "skill/ac-style@1.yaml",
        "hook/protect@1.yaml",
        "model/ac-proof@1.yaml",
        "mcp_server/fixture@1.yaml",
        "harness_profile/ac-harness@1.yaml",
        "agent_profile/ac-agent@1.yaml",
        "agent_profile/ac-proof@1.yaml",
    ):
        put(path)
    assert shown("mcp_server:fixture@1")["tools"] == ["lookup"]


def sealed_stage(manifest, expected_lock=None):
    from tests.acceptance.catalog_seal_walk import reopen

    sent = run_dev("send", str(DATA / "manifests" / manifest), "--no-approve")
    assert sent.returncode == 0, (sent.stdout, sent.stderr)
    receipt = json.loads(sent.stdout)
    if expected_lock is not None:
        assert receipt["lock_hash"] == expected_lock
    run = receipt["run_id"]
    plan = command(
        "launch", "plan", "--run-id", run, "--sections", "leaves", "--sections", "rules_and_hooks"
    )
    env = read_env()
    with database(env) as conn:
        tenant, hashes = conn.execute(
            "SELECT tenant_id, stage_configurations "
            "FROM mission_control.effective_run_configuration "
            "WHERE run_id=%s",
            (run,),
        ).fetchone()
    return (
        receipt | {"stage_hash": hashes["research"]},
        plan,
        asyncio.run(reopen(env, tenant, hashes["research"])),
    )


def test_ac_3_checked_and_sealed_configuration(fixture_server):
    seed_ac3()
    _, plan, cfg = sealed_stage("ac3.yaml")
    assert "127.0.0.1" in json.dumps(plan["leaves"])
    assert "Nothing under /protected/ is written." in json.dumps(plan["rules_and_hooks"])
    assert (
        cfg["set_by"].items()
        >= {
            "provider": "harness_profile",
            "model": "agent_profile",
            "hooks": "agent_profile",
            "capabilities": "agent_profile",
        }.items()
    )
    assert [i["ref"] for i in cfg["instruction_sections"]] == ["instruction_part:ac-brief@1", None]
    assert [i["ref"] for i in cfg["profiles"]] == [
        "agent_profile:ac-proof@1",
        "harness_profile:ac-harness@1",
    ]
    assert [i["key"] for i in cfg["features"]] == ["todo_list", "model_call_limit"]
    for row in [*cfg["profiles"], *cfg["skills"], cfg["model"], *cfg["mcp_servers"], *cfg["hooks"]]:
        assert row["hash"] == shown(row["ref"])["hash"]
    assert cfg["mcp_servers"][0]["tools"] == ["lookup"]


def test_ac_3_worker_record(fixture_server):
    from tests.acceptance.configured_worker_walk import assert_worker_run, run_ac3

    seed_ac3()
    out = find_generated_folder(ROOT) / "runs"
    seal = run_ac3(out)
    assert_worker_run(out, seal, shown("mcp_server:fixture@1")["definitions_hash"])


def test_ac_4_remote_definition_recovery(fixture_server):
    from tests.acceptance.configured_worker_walk import changed_definitions

    seed_ac3()
    changed_definitions(fixture_server, find_generated_folder(ROOT) / "runs")


def stored_vendor_key(name="openai_api_key", variable="OPENAI_API_KEY", host="api.openai.com"):
    """The vendor key a model item names, put in the tenant's store from the clone's `.env` when the
    store lacks it (10, R-10-83: the check refuses a key the store lacks). Its value goes on
    standard input and is never printed; this walk only checks and seals, so nothing is spent."""
    from tests.acceptance.test_10_sandbox_and_environment import secretctl

    names = {
        line["name"] for line in secretctl("access", "secret", "list", "--limit", "100")["secrets"]
    }
    if name in names:
        return
    lines = (ROOT / ".env").read_text(encoding="utf-8").splitlines()
    (value,) = [line.split("=", 1)[1].strip().strip('"') for line in lines
                if line.startswith(variable + "=")]  # fmt: skip
    assert value, f"{variable} is empty in .env"
    secretctl("access", "secret", "put", "--name", name, "--hosts", host, value=value)


def test_ac_3_sdk_research_seal():
    from tests.acceptance import sdk_research_walk

    stored_vendor_key()
    folder = DATA / "sdk_research"
    with sdk_research_walk.sources(ROOT):
        generation = sdk_research_walk.seed(folder, command)
        checked = compose_check(folder / "research.yaml")
        assert checked["outcome"] == "passed", checked["refusals"]
        with database(read_env()) as conn:
            (entries,) = conn.execute(
                "SELECT entries FROM mission_control.lock WHERE hash=%s", (checked["lock"]["hash"],)
            ).fetchone()
        locked = {entry["exact"]: entry["hash"] for entry in entries.values()}
        for ref in (
            "contract_profile:release-report@1",
            "transfer_profile:release-transfer@1",
            "workflow_profile:release-workflow@1",
            "schema:release-report@1",
            "check:release-unique-sdks@1",
        ):
            assert locked[ref] == shown(ref)["hash"]
        receipt, plan, cfg = sealed_stage(folder / "research.yaml", checked["lock"]["hash"])
        sdk_research_walk.assert_research_configuration(plan, cfg, locked)
        from hashlib import sha256
        from importlib.metadata import version

        from mission_control.domain.engine.canonical_json import hash_canonical

        with database(read_env()) as conn:
            (postgres,) = conn.execute("SHOW server_version").fetchone()
        db_contract = held_contract_version(read_env())
        table_dir = Path(read_env()["MC_PROVIDER_TABLE_DIR"])
        table_files = {
            path.relative_to(table_dir).as_posix(): "sha256:"
            + sha256(path.read_bytes()).hexdigest()
            for path in table_dir.rglob("*")
            if path.is_file()
        }
        with (table_dir / "providers/deep_agents.yaml").open() as stream:
            row = yaml.safe_load(stream)
        print(
            json.dumps(
                {
                    "seal": receipt,
                    "catalog_generation": generation,
                    "locked": locked,
                    "effective_configuration": cfg,
                    "launch_plan": plan,
                    "versions": {
                        "postgres": postgres,
                        "deepagents": version("deepagents"),
                        "mcp": version("mcp"),
                        "provider_pin": row["pin"],
                        "provider_table_digest": hash_canonical(table_files),
                        "provider_table_file_digests": table_files,
                        "database_contract_schema": db_contract,
                        "database_contract_distribution": version("mission-control-db-contract"),
                    },
                    "mcp_source": "Loopback MCP servers with synthetic release records",
                    "worker_started": False,
                    "external_spend_usd": 0,
                },
                sort_keys=True,
            )
        )


def test_ac_5_refused_widening_dropped_and_optional_hooks(fixture_server):
    seed_ac3()
    put("hook/watch@1.yaml")
    widened = compose_check(DATA / "manifests/ac5-widened.yaml")
    assert any(
        finding["code"] == "ENVIRONMENT_WIDENED"
        and finding["reason"] == "capabilities"
        and finding["where"].endswith("/environment/capabilities")
        for finding in widened["refusals"]
    )
    _, plan, cfg = sealed_stage("ac5-drop.yaml")
    assert "drops the hook" in json.dumps(plan["rules_and_hooks"]) and "hook:protect" in json.dumps(
        plan["rules_and_hooks"]
    )
    assert cfg["hooks"] == [] and cfg["dropped"] == {"hooks": ["hook:protect"]}
    required = compose_check(DATA / "manifests/ac5-compaction.yaml")
    assert "HOOK_EVENT_ABSENT" in {f["code"] for f in required["refusals"]}
    assert compose_check(DATA / "manifests/ac5-compaction-optional.yaml")["outcome"] == "passed"


def test_ac_6_retired_capability_and_latest():
    put("model/ac-proof@1.yaml")
    put("skill/ac-old@1.yaml")
    manifest = DATA / "manifests/ac6.yaml"
    checked = compose_check(manifest)
    assert checked["outcome"] == "passed"
    retired = command("catalog", "retire", "--ref", "skill:ac-old@1")
    assert retired["changed"] and retired["state"] == "retired"
    refused = command(
        "launch",
        "submit",
        manifest,
        "--workflow-id",
        checked["workflow_id"],
        "--lock-hash",
        checked["lock"]["hash"],
        refused=True,
    )
    assert refused["code"] == "CATALOG_MOVED" and "skill:ac-old@1" in json.dumps(refused)
    checked = compose_check(manifest)
    assert "NAME_RETIRED" in {r["code"] for r in checked["refusals"]}
    put("skill/ac-old@2.yaml")
    latest = compose_check(DATA / "manifests/ac6-latest.yaml")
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
        view = command("run", "show", "--run-id", run)
        assert view["result"] == "completed" and view["accepted"]
        units = command("run", "units", "--run-id", run)["units"]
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
        for name in ("catalog_put", "catalog_retire", "catalog_approve_tools", "catalog_revoke")
    }
    discovered = put("mcp_server/fixture@1.yaml")
    assert shown(discovered["ref"])["tools"] == ["lookup"]
    generation = int(discovered["generation"])
    path, ref = "mcp_server/ac9@1.yaml", "mcp_server:ac9@1"
    for reply, delta in [
        (
            command(
                "catalog",
                "put",
                DATA / "items" / path,
                "--profile",
                agent_profile,
                "--request-id",
                ids["catalog_put"],
            ),
            1,
        ),
        (put(path), 0),
        (command("catalog", "retire", "--ref", ref, "--request-id", ids["catalog_retire"]), 1),
        (command("catalog", "retire", "--ref", ref), 0),
    ]:
        generation += delta
        assert int(reply["generation"]) == generation
    fixture_server.touch()
    approved = command(
        "catalog", "approve", "tools", "--ref", ref, "--request-id", ids["catalog_approve_tools"]
    )
    assert approved["changed"] and int(approved["generation"]) == generation + 1
    row = shown(ref)
    assert row["tools"] == ["lookup", "lookup_more"]
    again = command("catalog", "approve", "tools", "--ref", ref)
    assert not again["changed"] and again["generation"] == row["generation"]

    revoked = command("catalog", "revoke", "--ref", ref, "--request-id", ids["catalog_revoke"])
    assert revoked["changed"] and int(revoked["generation"]) == int(row["generation"]) + 1
    assert not command("catalog", "revoke", "--ref", ref, "--request-id", ids["catalog_revoke"])[
        "changed"
    ]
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
            if operation == "catalog_put"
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


def test_ac_10_a_named_secret_in_a_remote_header(fixture_server):
    """10's AC-8 a: an MCP server item whose header names `fixture_key`. The API resolves it from
    the store at the probe, the work process once in the session's activity, and the fixture server
    answers with the SHA-256 of the header it received; the value is nowhere in the record."""
    import hashlib

    from tests.acceptance.sdk_gateway_walk import dev_json, opened_tool
    from tests.acceptance.test_10_sandbox_and_environment import MARKER, put_secret

    put_secret("fixture_key", ["keyed.fixture.test", "localhost"])
    put("mcp_server/keyed@1.yaml")
    put("model/ac10@1.yaml")
    assert shown("mcp_server:keyed@1")["tools"] == ["lookup"]
    sent = run_dev("send", str(DATA / "manifests" / "ac10.yaml"))
    assert sent.returncode == 0, (sent.stdout, sent.stderr)
    run = json.loads(sent.stdout)["run_id"]
    watched = run_dev("watch", run, "--timeout", "240")
    assert watched.returncode == 0, (watched.stdout, watched.stderr)
    entries = dev_json("record", run)["entries"]
    tools = {r["facts"]["tool"]: r for r in entries if r["kind"] == "tool_call"}
    call = tools["mcp__keyed__lookup"]
    assert call["state"] == "closed" and call["facts"]["status"] == "ok"
    result = str(opened_tool(run, call["address"])["result"])
    expected = hashlib.sha256(f"Bearer {MARKER}".encode()).hexdigest()
    assert f"authorization sha256: {expected}" in result, result
    assert MARKER not in json.dumps(entries) and MARKER not in result
