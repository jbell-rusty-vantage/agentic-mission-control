"""03 §18.2 on the real local API, with the PostgreSQL catalog and qualified test table."""

from __future__ import annotations

import asyncio
import json
import shutil
from collections.abc import Iterator
from copy import deepcopy
from pathlib import Path
from uuid import UUID, uuid4, uuid5

import httpx
import pytest
import yaml
from tests.acceptance.check_result_database import (
    check_result_database_walk,
)
from tests.acceptance.check_stopped_store import stopped_store_walk
from tests.acceptance.launch_walk import install
from tests.acceptance.test_01_architecture import (
    ROOT,
    bearer,
    mcp,
    missionctl,
    owner_token,
    profile_path,
    read_env,
    run_dev,
    stack_module,
)

from mission_control.adapters.postgres.scope import AsyncpgLoginPool, Scope
from mission_control.adapters.postgres.wrappers import reads
from mission_control.domain.surface.edge_types import TenantId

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
    "AC-13",
    "AC-14",
    "AC-15",
    "AC-16",
    "AC-17",
    "AC-18",
    "AC-19",
)
FIXTURES = ROOT / "tests/tables/compiler/fixtures"
F0 = FIXTURES / "manifests/f0.yaml"
PROVIDERS = ROOT / "src/mission_control/domain/search/table_data"


def restart(seed: Path | None = None) -> None:
    options = ("--set", f"MC_SEED_DIR={seed}") if seed else ()
    result = run_dev("restart", "api", *options)
    assert result.returncode == 0, result.stderr


def active_refs() -> set[str]:
    """Every active item version the owner sees, through catalog_list's pages."""
    settings = read_env()
    refs: set[str] = set()
    after: str | None = None
    while True:
        fields: dict[str, object] = {"limit": 25, "state": "active"}
        if after:
            fields["after"] = after
        reply = httpx.post(
            f"{settings['MC_API_URL']}/v1/reads/catalog_list",
            headers=bearer(owner_token(settings)),
            json=fields,
            timeout=30,
        ).json()["reply"]
        refs.update(line["ref"] for line in reply["lines"])
        after = reply["page"]["next"]
        if not reply["page"]["more"] or not after:
            return refs


def retire(refs: set[str]) -> None:
    settings = read_env()
    for ref in sorted(refs):
        httpx.post(
            f"{settings['MC_API_URL']}/v1/acts/catalog_retire",
            headers=bearer(owner_token(settings)),
            json={"ref": ref},
            timeout=30,
        )


@pytest.fixture(scope="module")
def seed(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    """The walk's seed folders are loaded into the stack's database as the owner's items. Retire
    what the walk added, so a stack on a shared database keeps the owner's catalog as it was
    (2026-12-10: the walk left seven test items in aieng-local)."""
    folder = tmp_path_factory.mktemp("compiler") / "seed"
    shutil.copytree(FIXTURES / "seed_f0", folder)
    before = active_refs()
    try:
        restart(folder)
        yield folder
    finally:
        restart()
        retire(active_refs() - before)


def api(
    command: str, manifest: bytes, *, token: str | None = None, **fields: object
) -> httpx.Response:
    settings = read_env()
    mode = "acts" if command in ("workflow_compose", "launch_submit") else "reads"
    return httpx.post(
        f"{settings['MC_API_URL']}/v1/{mode}/{command}",
        headers=bearer(token or owner_token(settings)),
        files={
            "manifest": ("manifest.yaml", manifest),
            "request": (None, json.dumps(fields), "application/json"),
        },
        timeout=30,
    )


def compose(manifest: bytes, **fields: str) -> dict:
    """`workflow_compose`'s whole reply: `validate`, then `check` when validate refused nothing."""
    response = api("workflow_compose", manifest, **fields)
    assert response.status_code == 200, response.text
    return response.json()["reply"]


def check(manifest: bytes, **fields: str) -> dict:
    """The catalog check of `workflow_compose`, for a manifest offline validation passes."""
    reply = compose(manifest, **fields)
    assert reply["check"] is not None, reply
    return reply["check"]


async def stored(reply: dict):
    env = read_env()
    installation = await asyncio.to_thread(Path(env["MC_INSTALLATION_FILE"]).read_bytes)
    tenant = yaml.safe_load(installation)["tenant"]
    scope = Scope(TenantId(UUID(tenant["id"])), tenant["application"])
    pool = AsyncpgLoginPool("mc_api", env["MC_DATABASE_URL_API"])
    try:
        rows = await reads.check_result_by_manifest(
            pool, scope, scope.tenant, reply["manifest_hash"], 1000
        )
        (row,) = [row for row in rows if str(row.id) == reply["check_result"]]
        locks = (
            await reads.lock_by_hash(pool, scope, scope.tenant, row.lock_hash)
            if row.lock_hash
            else []
        )
        return row, locks
    finally:
        await pool.close()


def broken_binding() -> bytes:
    return F0.read_bytes().replace(b"from: scan.sdks", b"from: scan.sdk")


def test_ac_1_validate_with_api_stopped(seed: Path, tmp_path: Path) -> None:
    stack = stack_module()
    path = tmp_path / "invalid.yaml"
    path.write_bytes(F0.read_bytes().replace(b"kind: agent", b"kind: agnet", 1))
    try:
        stack.stop_process("api")
        assert not stack.is_health_answering(read_env()["MC_API_BIND"])
        result = missionctl("workflow", "validate", str(path), "--json")
        assert result.returncode == 0, result.stdout
        reply = json.loads(result.stdout)["reply"]
        refusal = next(r for r in reply["refusals"] if r["code"] == "KIND_UNKNOWN")
        assert refusal["where"] == "/workflow/stages/scan/kind"
        assert refusal["remedy"]["edit"] == {
            "op": "replace",
            "pointer": refusal["where"],
            "value": "agent",
        }
        assert reply["not_checked"]
    finally:
        restart(seed)


def test_ac_2_check_and_store_one_lock(seed: Path) -> None:
    response = api("workflow_compose", F0.read_bytes()).json()
    reply = response["reply"]["check"]
    row, locks = asyncio.run(stored(reply))
    assert reply["outcome"] == row.outcome == "passed"
    assert str(uuid5(row.tenant_id, response["request_id"])) == reply["workflow_id"]
    assert reply["read_at"]["provider_table_version"] == row.provider_table_version
    assert len(locks) == 1 and locks[0].hash == reply["lock"]["hash"]
    assert reply["forecast"] is reply["forecast_hash"] is None
    assert "FORECAST_UNAVAILABLE" in {w["code"] for w in reply["warnings"]}


def test_ac_3_missing_outputs(seed: Path) -> None:
    manifest = yaml.safe_load(F0.read_bytes())
    del manifest["workflow"]["stages"][1]["outputs"]
    reply = check(yaml.safe_dump(manifest).encode())
    assert reply["outcome"] == "open"
    assert ("OUTPUT_MISSING", "/workflow/stages/summarize/outputs") in [
        (i["code"], i["where"]) for i in reply["open_items"]
    ]
    row, locks = asyncio.run(stored(reply))
    assert row.lock_hash is None and not locks


def test_ac_4_binding_edit(seed: Path) -> None:
    manifest = broken_binding()
    # A binding to no output is refused by offline validation, so the catalog check does not run
    # and records no check result.
    reply = compose(manifest)
    assert reply["outcome"] == "refused" and reply["check"] is None
    refusal = reply["validate"]["refusals"][0]
    assert (refusal["code"], refusal["reason"]) == ("BINDING_UNCOVERED", "no_such_output")
    assert refusal["remedy"]["edit"] == {
        "op": "replace",
        "pointer": "/workflow/stages/summarize/inputs/sdks/from",
        "value": "scan.sdks",
    }
    assert manifest == broken_binding()


def test_ac_5_latest_refs(seed: Path) -> None:
    original = F0.read_bytes()
    _, locks = asyncio.run(stored(check(original)))
    entries = locks[0].entries
    if isinstance(entries, str):
        entries = json.loads(entries)
    for ref in ("provider:deep_agents", "model:default"):
        item = entries[ref + "@latest"]
        assert item["written"] == ref + "@latest" and item["exact"].startswith(ref + "@")
        assert not item["exact"].endswith("@latest") and item["hash"].startswith("sha256:")
    assert F0.read_bytes() == original


def test_ac_6_repeat_and_move_generation(seed: Path) -> None:
    manifest = F0.read_bytes()
    first = check(manifest)
    second = check(manifest, workflow_id=first["workflow_id"])
    assert first["check_result"] == second["check_result"]
    ref = f"instruction_part:unread-{uuid4().hex}@1"
    path = seed.parent / "unread.yaml"
    path.write_text(
        yaml.safe_dump({"ref": ref, "body": {"text": "One instruction."}}), encoding="utf-8"
    )
    put = missionctl("catalog", "put", str(path), "--json")
    assert put.returncode == 0 and json.loads(put.stdout)["reply"]["created"], put.stdout
    third = check(manifest, workflow_id=first["workflow_id"])
    assert third["check_result"] != first["check_result"]
    assert third["read_at"]["catalog_generation"] != first["read_at"]["catalog_generation"]
    assert third["lock"] == first["lock"] and asyncio.run(stored(first))[1]


def test_ac_11_fit_agrees_across_surfaces(seed: Path) -> None:
    result = api("workflow_fit", F0.read_bytes(), stage="/workflow/stages/summarize").json()[
        "reply"
    ]
    cli = missionctl("workflow", "fit", str(F0), "--stage", "/workflow/stages/summarize", "--json")
    assert json.loads(cli.stdout)["reply"] == result
    assert [(line["outcome"], line["refusals"]) for line in result["lines"]] == [("fits", [])]
    partial = yaml.safe_load(F0.read_bytes())
    partial["workflow"]["stages"][1]["outputs"] = []
    report = api(
        "workflow_fit", yaml.safe_dump(partial).encode(), stage="/workflow/stages/summarize"
    ).json()["reply"]
    assert report["lines"] == [] and not report["refusals"]
    assert [(i["code"], i["where"]) for i in report["open_items"]] == [
        ("OUTPUT_MISSING", "/workflow/stages/summarize/outputs")
    ]
    missing = api("workflow_fit", F0.read_bytes(), stage="missing")
    assert missing.json()["refusals"][0]["code"] == "STAGE_NOT_FOUND"


def test_ac_12_refusal_parity_and_bound(seed: Path, tmp_path: Path) -> None:
    manifest = broken_binding()
    path = tmp_path / "binding.yaml"
    path.write_bytes(manifest)
    expected = compose(manifest)["validate"]["refusals"]
    cli = missionctl("workflow", "compose", str(path), "--json")
    assert json.loads(cli.stdout)["reply"]["validate"]["refusals"] == expected
    env = read_env()
    message = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "workflow_compose", "arguments": {"manifest": manifest.decode()}},
    }
    tool = mcp(env, message, owner_token(env)).json()["result"]
    assert not tool["isError"]
    assert tool["structuredContent"]["reply"]["validate"]["refusals"] == expected

    # The bound of the catalog check's reply: forty outputs whose schemas the catalog does not
    # hold give forty NAME_NOT_FOUND refusals, all stored, the reply cut to its budget. Since
    # `check` folded into workflow_compose (U16), the check runs only on a manifest offline
    # validation passes, so the refusals are the catalog's (before U16: forty bindings to no
    # output, which validation now refuses first).
    document = yaml.safe_load(F0.read_bytes())
    outputs = document["workflow"]["stages"][0]["outputs"]
    outputs[1:] = [
        dict(deepcopy(outputs[0]), name=f"extra{i}", schema=f"schema:sdk-list@{100 + i}", facts=[])
        for i in range(39)
    ]
    outputs[0]["schema"] = "schema:sdk-list@99"
    reply = check(yaml.safe_dump(document).encode())
    row, _ = asyncio.run(stored(reply))
    all_refusals = json.loads(row.refusals) if isinstance(row.refusals, str) else row.refusals
    assert len(all_refusals) == reply["counts"]["refusals"] == 40
    assert 0 < reply["omitted"]["refusals"] == 40 - len(reply["refusals"])
    assert reply["characters"] == len(json.dumps(reply, ensure_ascii=False)) <= 8000
    # A huge stage key makes validation's refusals exceed the budget (66,093 characters on
    # 2026-12-12): compose cuts its `validate` part to the check's 8,000 characters, shortening
    # each oversized refusal, and says that workflow_validate returns them whole (U17).
    oversized = yaml.safe_load(F0.read_bytes())
    oversized["workflow"]["stages"][0].update(key="s" + "a" * 9000, kind="agnet")
    manifest = yaml.safe_dump(oversized).encode()
    bounded = compose(manifest)
    whole = api("workflow_validate", manifest).json()["reply"]
    assert len(json.dumps(whole, ensure_ascii=False)) > 8000
    assert bounded["outcome"] == "refused" and bounded["check"] is None
    assert len(json.dumps(bounded["validate"], ensure_ascii=False)) <= 8000
    codes = [refusal["code"] for refusal in bounded["validate"]["refusals"]]
    assert codes == [refusal["code"] for refusal in whole["refusals"]][: len(codes)]
    first = bounded["validate"]["refusals"][0]
    assert set(first) == set(expected[0]) and first["remedy"]["edit"] is None
    assert len(first["where"]) <= 300
    assert "workflow_validate returns them whole" in bounded["next"][0]


def test_ac_14_tenant_and_write_guards(seed: Path) -> None:
    check_result_database_walk()


def test_ac_15_invalid_seed_startup_and_unavailable_store(seed: Path) -> None:
    broken = seed / "schema/broken@1.yaml"
    log = ROOT / "deployments/local/.generated/logs/api.log"
    offset = log.stat().st_size
    try:
        broken.write_bytes(b"ref: [\n")
        failed = run_dev("restart", "api", "--set", f"MC_SEED_DIR={seed}")
        assert failed.returncode != 0
        with log.open("rb") as stream:
            stream.seek(offset)
            output = stream.read().decode("utf-8")
        assert "CATALOG_SEED_INVALID" in output and broken.name in output, output
    finally:
        broken.unlink(missing_ok=True)
        restart(seed)
    assert check(F0.read_bytes())["outcome"] == "passed"
    stopped_store_walk()


def test_f1_check_through_missionctl(tmp_path: Path) -> None:
    """The MCB-10 first proof on an installed stack. Restore the release table even on failure."""
    f1 = FIXTURES / "manifests/f1.yaml"
    original = f1.read_bytes()
    assert original.count(b"from: merge.report,") == 1
    broken = tmp_path / "f1-invalid.yaml"
    broken.write_bytes(original.replace(b"from: merge.report,", b"from: merge.repor,"))
    try:
        restart(FIXTURES / "seed_f1")
        for path, outcome in ((f1, "passed"), (broken, "refused")):
            cli = missionctl("workflow", "compose", str(path), "--json")
            assert cli.returncode == 0, cli.stdout
            envelope = json.loads(cli.stdout)
            if outcome == "refused":
                # A binding to no output: offline validation refuses it and the check never runs.
                composed = envelope["reply"]
                assert composed["outcome"] == outcome and composed["check"] is None
                (refusal,) = composed["validate"]["refusals"]
                assert (refusal["code"], refusal["reason"]) == (
                    "BINDING_UNCOVERED",
                    "no_such_output",
                )
                assert refusal["remedy"]["edit"] == {
                    "op": "replace",
                    "pointer": "/workflow/stages/audit/inputs/report/from",
                    "value": "merge.report",
                }
                print(cli.stdout.rstrip())
                continue
            reply = envelope["reply"]["check"]
            row, locks = asyncio.run(stored(reply))
            assert reply["outcome"] == outcome == row.outcome
            assert str(uuid5(row.tenant_id, envelope["request_id"])) == reply["workflow_id"]
            assert row.provider_table_version == reply["read_at"]["provider_table_version"]
            assert reply["counts"]["lock_entries"] == reply["lock"]["count"] == 10
            assert [w["code"] for w in reply["warnings"]] == ["FORECAST_UNAVAILABLE"]
            assert len(locks) == 1 and locks[0].hash == reply["lock"]["hash"]
            entries = locks[0].entries
            assert len(json.loads(entries) if isinstance(entries, str) else entries) == 10
            print(cli.stdout.rstrip())
    finally:
        restart()


def submit(document: bytes, checked: dict, *, token: str | None = None, **fields: object) -> dict:
    request = {
        "workflow_id": checked["workflow_id"],
        "lock_hash": checked["lock"]["hash"],
        "inputs": {"topic": "SDK versions"},
        **fields,
    }
    return api("launch_submit", document, token=token, **request).json()


async def sealed_product(run: dict) -> dict:
    from mission_control.bootstrap.process_settings import read_settings
    from mission_control.bootstrap.serving import build_object_storage

    env = read_env()
    installation = yaml.safe_load(
        await asyncio.to_thread(Path(env["MC_INSTALLATION_FILE"]).read_bytes)
    )
    tenant = installation["tenant"]
    scope = Scope(TenantId(UUID(tenant["id"])), tenant["application"])
    pool = AsyncpgLoginPool("mc_api", env["MC_DATABASE_URL_API"])
    blobs, _, close = build_object_storage("api", read_settings("api", env), pool)
    try:
        (view,) = await reads.launch_view(pool, scope, UUID(run["run_id"]))
        assert view.configuration_hash == run["configuration_hash"] and view.run_status == "pending"
        config = json.loads(await blobs.get(scope.tenant, view.document_hash))
        return json.loads(await blobs.get(scope.tenant, config["stable"]["compile_product_hash"]))
    finally:
        await close()
        await pool.close()


def test_ac_7_submit_checked_graph(seed: Path) -> None:
    doc = F0.read_bytes()
    checked = check(doc)
    envelope = submit(doc, checked)
    product = asyncio.run(sealed_product(envelope["reply"]))
    assert len(product["transfer_table"]) == 2 and not product["graph"]["ceilings"]
    assert "@latest" not in json.dumps(product["graph"])
    assert checked["forecast_hash"] is None and checked["lock"]["count"] == 6


def assert_unsealed(envelope: dict, code: str, where: str = "") -> dict:
    from mission_control.domain.launch.launch_ids import run_id_for

    (finding,) = envelope["refusals"]
    assert (finding["code"], finding["where"]) == (code, where)
    env = read_env()
    tenant = yaml.safe_load(Path(env["MC_INSTALLATION_FILE"]).read_bytes())["tenant"]
    run_id = run_id_for(TenantId(UUID(tenant["id"])), envelope["request_id"])
    response = httpx.post(
        f"{env['MC_API_URL']}/v1/reads/run_show",
        json={"run_id": str(run_id)},
        headers=bearer(owner_token(env)),
        timeout=30,
    )
    assert response.json()["refusals"][0]["code"] == "RUN_NOT_FOUND"
    return finding


def test_ac_8_revision_mismatch(seed: Path) -> None:
    doc = F0.read_bytes()
    assert_unsealed(
        submit(doc.replace(b"in one page", b"in one Page", 1), check(doc)),
        "LOCK_REVISION_MISMATCH",
    )


def test_ac_9_retired_item(seed: Path) -> None:
    doc = F0.read_bytes()
    checked = check(doc)
    ref = "schema:sdk-list@1"
    try:
        retired = missionctl("catalog", "retire", "--ref", ref, "--json")
        assert retired.returncode == 0 and json.loads(retired.stdout)["reply"]["changed"], (
            retired.stdout
        )
        refusal = assert_unsealed(submit(doc, checked), "CATALOG_MOVED")
        assert "schema:sdk-list@1" in refusal["what"] and "retired" in refusal["what"]
        assert "sha256:" in refusal["what"]
    finally:
        restart(seed)


def test_ac_10_provider_cell_lost_qualification(seed: Path, tmp_path: Path) -> None:
    doc = F0.read_bytes()
    checked = check(doc)
    folder = tmp_path / "table"
    shutil.copytree(PROVIDERS, folder)
    file = folder / "providers/deep_agents.yaml"
    provider = yaml.safe_load(file.read_bytes())
    provider["cells"]["submit_tool"]["proof_state"] = "tested"
    file.write_text(yaml.safe_dump(provider), encoding="utf-8")
    try:
        started = run_dev(
            "restart",
            "api",
            "--set",
            f"MC_SEED_DIR={seed}",
            "--set",
            f"MC_PROVIDER_TABLE_DIR={folder}",
        )
        assert started.returncode == 0, started.stderr
        finding = assert_unsealed(
            submit(doc, checked), "CELL_NOT_QUALIFIED", "/workflow/environment/provider"
        )
        assert finding["reason"] == "tested" and finding["what"].endswith(" Also: summarize.")
    finally:
        restart(seed)


def test_ac_13_agent_and_owner_check_and_submit(seed: Path) -> None:
    env = read_env()
    minted = install("--mint", "--agent", "compiler")
    assert minted.returncode == 0, minted.stderr
    profile = profile_path(env).with_name(f"{env['MC_INSTALLATION']}-compiler.json")
    agent = json.loads(profile.read_bytes())["token"]
    doc = F0.read_bytes()
    owner_check = check(doc)
    owner = str(asyncio.run(stored(owner_check))[0].subject_id)
    workflow_id = owner_check["workflow_id"]
    for kind, token in (("agent", agent), ("person", owner_token(env))):
        checked = api("workflow_compose", doc, token=token, workflow_id=workflow_id).json()[
            "reply"
        ]["check"]
        row, _ = asyncio.run(stored(checked))
        actors = (
            json.loads(row.actor_chain) if isinstance(row.actor_chain, str) else row.actor_chain
        )
        assert actors[-1]["kind"] == kind
        assert str(row.subject_id) == owner and (actors[-1]["principal"] == owner) == (
            kind == "person"
        )
        assert submit(doc, checked, token=token)["reply"]["approval_state"] == "pending"


def test_ac_17_prepare_without_start(seed: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from temporalio.client import Client
    from temporalio.service import RPCError, RPCStatusCode
    from tests.acceptance.checked_submission_probe import observe_submission

    from mission_control.domain.engine.temporal_names import derive_run_workflow_id

    run = asyncio.run(observe_submission(seed, PROVIDERS, F0.read_bytes(), monkeypatch))
    env = read_env()
    tenant = yaml.safe_load(Path(env["MC_INSTALLATION_FILE"]).read_bytes())["tenant"]

    async def verify() -> None:
        client = await Client.connect(
            env["MC_TEMPORAL_ADDRESS"], namespace=env["MC_TEMPORAL_NAMESPACE"]
        )
        name = derive_run_workflow_id(
            env["MC_INSTALLATION"], tenant["application"], UUID(run["run_id"])
        )
        with pytest.raises(RPCError) as error:
            await client.get_workflow_handle(name).describe()
        assert error.value.status == RPCStatusCode.NOT_FOUND

    asyncio.run(verify())


def test_ac_18_lock_scoped_to_workflow(seed: Path) -> None:
    doc = F0.read_bytes()
    other = check(doc.replace(b"model:default@latest", b"model:default@1"))
    checked = check(doc)
    assert checked["workflow_id"] != other["workflow_id"]
    assert_unsealed(submit(doc, checked, workflow_id=other["workflow_id"]), "LOCK_NOT_FOUND")


def test_ac_19_f1_submits(seed: Path) -> None:
    doc = (FIXTURES / "manifests/f1.yaml").read_bytes()
    try:
        restart(FIXTURES / "seed_f1")
        checked = check(doc)
        assert checked["outcome"] == "passed" and checked["lock"]["count"] == 10
        assert (
            submit(
                doc,
                checked,
                inputs={
                    "topic": "SDK versions",
                    "scope": {"deep": False, "depth": 1, "vendors": ["python"]},
                },
            )["reply"]["approval_state"]
            == "pending"
        )
    finally:
        restart(seed)
