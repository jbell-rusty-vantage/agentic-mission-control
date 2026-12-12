"""04 section 18.3, through generated surfaces, PostgreSQL and Temporal."""

import asyncio
import base64
import json
import os
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4, uuid5

import httpx
import psycopg
import pytest
import yaml
from temporalio.client import Client
from tests.acceptance.launch_sql_parity import (
    assert_revoked_rows,
    assert_started_rows,
    assert_submitted_rows,
    run_sql_parity,
)
from tests.acceptance.launch_walk import MANIFESTS, LaunchWalk, install
from tests.acceptance.test_01_architecture import (
    ROOT,
    mcp,
    missionctl,
    owner_token,
    profile_path,
    read_env,
    run_dev,
)
from tests.acceptance.test_03_manifest_and_compiler import FIXTURES, restart

from mission_control.bootstrap.install import mint_credential
from mission_control.domain.engine.temporal_names import derive_run_workflow_id

CRITERIA = (
    "AC-11",
    "AC-1",
    "AC-2",
    "AC-3",
    "AC-4",
    "AC-5",
    "AC-6",
    "AC-7",
    "AC-8",
    "AC-9",
    "AC-12",
    "AC-10",
)


@contextmanager
def database(env: dict):
    tenant = yaml.safe_load(Path(env["MC_INSTALLATION_FILE"]).read_bytes())["tenant"]
    with psycopg.connect(env["MC_DATABASE_URL_ADMIN"]) as conn:
        conn.execute("SET LOCAL ROLE mc_owner")
        conn.execute("SELECT set_config('mc.tenant_id', %s, true)", (tenant["id"],))
        yield conn


def test_ac_1_person_launch_to_completion():
    from tests.acceptance.engine_walk import configured, wait_for_end
    from tests.acceptance.launch_start_walks import person_launch

    with configured(FIXTURES / "seed_f0"):
        minted = install("--mint", "--agent", "heal-mcb")
        assert minted.returncode == 0, minted.stderr
        walk = LaunchWalk(MANIFESTS / "f0.yaml", {"topic": "agent SDKs"}, "heal-mcb")
        seal = person_launch(walk)
        wait_for_end(walk, seal)
        fields = {"run_id": seal["run_id"]}
        plan = walk.reply(walk.request("launch_plan", fields))
        assert plan["plan_hash"] == seal["plan_hash"]
        approval = walk.reply(walk.request("launch_approval", {"approval_id": seal["approval_id"]}))
        assert approval["state"] == "used"
        result = walk.reply(walk.request("run_units", fields))
        assert [(row["address"], row["status"]) for row in result["units"]] == [
            ("scan", "accepted"),
            ("summarize", "accepted"),
        ]


def principals(env: dict) -> list:
    with database(env) as conn:
        return conn.execute(
            "SELECT id, kind, issuer_subject, written_by FROM mission_control.principal "
            "ORDER BY kind"
        ).fetchall()


def refused(response, status: int, code: str, reason: str | None = None) -> dict:
    assert response.status_code == status, response.text
    refusal = response.json()["refusals"][0]
    assert (refusal["code"], refusal["reason"]) == (code, reason), refusal
    return refusal


@pytest.fixture(scope="module")
def walk() -> Iterator[LaunchWalk]:
    minted = install("--mint", "--agent", "launch-walk")
    assert minted.returncode == 0, minted.stderr
    restart(FIXTURES / "seed_f0")
    try:
        yield LaunchWalk(MANIFESTS / "f0.yaml", {"topic": "agent SDKs"}, agent="launch-walk")
    finally:
        restart()


def test_ac_11_installer():
    fresh = run_dev("up", "--fresh")
    assert fresh.returncode == 0, fresh.stderr
    env = read_env()
    seed = yaml.safe_load(Path(env["MC_INSTALLATION_FILE"]).read_bytes())
    tenant = UUID(seed["tenant"]["id"])
    owner = profile_path(env)
    original_profile = owner.read_bytes()
    rows = principals(env)
    assert rows == [
        (UUID(seed["owner"]["principal"]), "person", seed["owner"]["subject"], "installer"),
        (uuid5(tenant, "service:engine"), "service", "service:engine", "installer"),
    ]
    assert install().returncode == 0 and principals(env) == rows
    agent_id = uuid5(tenant, "agent:build")
    tokens = []
    for _ in range(2):
        minted = install("--mint", "--agent", "build")
        assert minted.stdout.splitlines() == [str(agent_id)], minted.stderr
        assert principals(env) == [(agent_id, "agent", "agent:build", "installer"), *rows]
        file = owner.with_name(f"{env['MC_INSTALLATION']}-build.json")
        if os.name == "posix":
            assert file.stat().st_mode & 0o077 == 0
        profile = json.loads(file.read_bytes())
        assert profile["server"] == env["MC_API_URL"] and profile["kind"] == "agent"
        tokens.append(profile["token"])
        claims = json.loads(base64.urlsafe_b64decode(tokens[-1].split(".")[1] + "=="))
        assert claims["act"] == {"iss": env["MC_ISSUER"], "sub": seed["owner"]["subject"]}
        assert claims["sub"] == "agent:build" and claims["exp"] - claims["iat"] == 43200
        status = httpx.post(
            env["MC_API_URL"] + "/v1/reads/system_status",
            headers={"Authorization": "Bearer " + tokens[-1]},
        )
        assert status.status_code == 200
    assert tokens[0] != tokens[1] and owner.read_bytes() == original_profile
    for args, reason in [
        (("--agent", "build"), "missing_field"),
        (("--mint", "--agent", "Build"), "wrong_type"),
    ]:
        bad = install(*args)
        assert bad.returncode == 1
        refusal = json.loads(bad.stderr)["refusals"][0]
        assert (refusal["code"], refusal["reason"]) == ("REQUEST_INVALID", reason)
        assert ("--mint" if reason == "missing_field" else "--agent") in refusal["why"]


def test_ac_2_person_only(walk):
    seal = walk.submit()
    approval = {"approval_id": seal["approval_id"]}
    agent_id = uuid5(
        UUID(yaml.safe_load(Path(walk.env["MC_INSTALLATION_FILE"]).read_bytes())["tenant"]["id"]),
        "agent:launch-walk",
    )
    for op, fields in [
        ("launch_approve", walk.decision(seal)),
        ("launch_revoke_approval", approval),
        ("access_revoke_principal", {"principal_id": str(agent_id)}),
    ]:
        refused(walk.request(op, fields), 403, "PERSON_ONLY")
    for token in (walk.agent, owner_token(walk.env)):
        names = {
            t["name"]
            for t in mcp(
                walk.env, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, token
            ).json()["result"]["tools"]
        }
        assert "launch_approve" not in names
        if token == walk.agent:
            assert names.isdisjoint({"launch_revoke_approval", "access_revoke_principal"})
    call = mcp(
        walk.env,
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "launch_approve", "arguments": walk.decision(seal)},
        },
        owner_token(walk.env),
    )
    assert "OPERATION_UNKNOWN" in call.text and "not_on_transport" in call.text
    result = missionctl("launch", "approve", "--json")
    assert result.returncode == 1 and "OPERATION_UNKNOWN" in result.stdout + result.stderr
    view = walk.reply(walk.request("launch_approval", approval))
    assert view["state"] == "pending" and view["answer"] is None
    assert httpx.get(view["link"]).status_code == 404


def test_ac_3_start_pending(walk):
    seal = walk.submit()
    fields = {"run_id": seal["run_id"]}
    refusal = refused(walk.request("launch_start", fields), 403, "APPROVAL_REQUIRED", "pending")
    assert all(seal[k] in refusal["why"] for k in ("approval_id", "configuration_hash"))
    assert (
        refusal["remedy"]["text"]
        == "Ask a person to approve it with launch_approve, then send launch_start again."
    )
    assert refusal["kind"] == "needs_person" and refusal["retry_safe"] is False
    assert walk.reply(walk.request("run_show", fields))["status"] == "pending"
    with database(walk.env) as conn:
        assert conn.execute(
            "SELECT count(*) FROM mission_control.launch_decision WHERE run_id=%s",
            (seal["run_id"],),
        ).fetchone() == (0,)


def test_ac_4_mismatch_decline_revoke(walk):
    seal, other = walk.submit(), walk.submit()
    for field, reason in [("configuration_hash", "configuration"), ("plan_hash", "plan")]:
        mismatch = refused(
            walk.request("launch_approve", walk.decision(seal) | {field: other[field]}, owner=True),
            422,
            "CONFIGURATION_MISMATCH",
            reason,
        )
        assert other[field] in mismatch["why"] and seal[field] in mismatch["why"]
    assert (
        walk.reply(walk.request("launch_approve", walk.decision(seal, "no"), owner=True))["state"]
        == "revoked"
    )
    declined = refused(
        walk.request("launch_start", {"run_id": seal["run_id"]}),
        403,
        "APPROVAL_REVOKED",
        "declined",
    )
    answered = walk.reply(walk.request("launch_approval", {"approval_id": seal["approval_id"]}))
    assert answered["answered_by"] in declined["why"]
    assert utc_text(answered["answered_at"]) in declined["why"]
    first = walk.reply(
        walk.request("launch_revoke_approval", {"approval_id": other["approval_id"]}, owner=True)
    )
    assert first == walk.reply(
        walk.request("launch_revoke_approval", {"approval_id": other["approval_id"]}, owner=True)
    )
    refused(
        walk.request("launch_approve", walk.decision(other), owner=True),
        403,
        "APPROVAL_REVOKED",
        "revoked",
    )
    revoked = refused(
        walk.request("launch_start", {"run_id": other["run_id"]}),
        403,
        "APPROVAL_REVOKED",
        "revoked",
    )
    assert (
        answered["answered_by"] in revoked["why"]
        and utc_text(first["revoked_at"]) in revoked["why"]
    )

    assert_revoked_rows(walk, seal, other)


def utc_text(stamp):
    return datetime.fromisoformat(stamp).astimezone(UTC).isoformat().replace("+00:00", "Z")


def test_ac_5_concurrent_answers(walk):
    seal = walk.submit()

    def answer(item):
        choice, request_id = item
        return walk.request(
            "launch_approve", walk.decision(seal, choice), owner=True, request_id=request_id
        )

    choices = [("yes", uuid4().hex), ("no", uuid4().hex)]
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(answer, choices))
    assert sorted(r.status_code for r in responses) == [200, 422]
    for choice, response in zip(choices, responses, strict=True):
        if response.status_code == 200:
            assert walk.reply(answer(choice)) == walk.reply(response)
            assert (
                walk.reply(walk.request("launch_approval", {"approval_id": seal["approval_id"]}))[
                    "answer"
                ]
                == choice[0]
            )
        else:
            loss = refused(response, 422, "APPROVAL_NOT_PENDING", "answered")
            actual = walk.reply(
                walk.request("launch_approval", {"approval_id": seal["approval_id"]})
            )
            assert actual["answer"] in loss["why"] and actual["answered_by"] in loss["why"]
            assert utc_text(actual["answered_at"]) in loss["why"]
    with database(walk.env) as conn:
        assert conn.execute(
            "SELECT jsonb_array_length(approvals) FROM mission_control.approval WHERE id=%s",
            (seal["approval_id"],),
        ).fetchone() == (1,)


def test_ac_6_concurrent_starts(walk):
    seal = walk.submit()
    walk.reply(walk.request("launch_approve", walk.decision(seal), owner=True))

    def start(request_id):
        return walk.reply(
            walk.request("launch_start", {"run_id": seal["run_id"]}, request_id=request_id)
        )

    requests = [uuid4().hex for _ in range(3)]
    with ThreadPoolExecutor(max_workers=2) as pool:
        starts = [*pool.map(start, requests[:2])]
    starts.append(start(requests[-1]))
    winning = next(i for i, reply in enumerate(starts) if not reply["already_active"])
    assert_started_rows(walk, seal, starts[winning], requests[winning])
    assert sorted(s["already_active"] for s in starts) == [False, True, True]
    assert len({(s["decision_id"], s["decision_kind"], s["sponsor"]) for s in starts}) == 1

    seed = yaml.safe_load(Path(walk.env["MC_INSTALLATION_FILE"]).read_bytes())

    async def verify():
        client = await Client.connect(
            walk.env["MC_TEMPORAL_ADDRESS"], namespace=walk.env["MC_TEMPORAL_NAMESPACE"]
        )
        workflow = derive_run_workflow_id(
            walk.env["MC_INSTALLATION"], seed["tenant"]["application"], UUID(seal["run_id"])
        )
        for _ in range(20):
            rows = [x async for x in client.list_workflows(query=f"WorkflowId = '{workflow}'")]
            if rows:
                assert len(rows) == 1
                return
            await asyncio.sleep(0.25)
        pytest.fail("Temporal visibility has no execution for the run")

    asyncio.run(verify())


def test_ac_7_repeat_submit(walk):
    previous = walk.submit()
    walk.reply(walk.request("launch_approve", walk.decision(previous), owner=True))
    walk.reply(walk.request("launch_start", {"run_id": previous["run_id"]}))
    request_id = uuid4().hex
    first = walk.submit(request_id)
    assert walk.submit(request_id) == first
    assert len(first["changed"]) == 7 and all(
        row["result"] == "equal" and not row["first_approval"] for row in first["changed"]
    )
    stages = walk.reply(walk.request("launch_plan", {"run_id": first["run_id"]}))["stages"]
    assert all(not stage["new"] for stage in stages)
    second = walk.submit()
    assert all(
        first[k] != second[k] for k in ("run_id", "approval_id", "short_code", "configuration_hash")
    )

    assert_submitted_rows(walk, first, second)


def test_ac_8_a_recorded_start_is_healed(walk):
    from tests.acceptance.engine_walk import wait_for_end
    from tests.acceptance.launch_start_walks import heal_recorded_start

    wait_for_end(walk, heal_recorded_start(walk))


def test_ac_9_invalid_inputs(walk):
    for inputs, expected in [
        ({}, ["missing"]),
        ({"topic": "agent SDKs", "depth": 2}, ["unknown"]),
        ({"depth": 2}, ["unknown", "missing"]),
    ]:
        request_id = uuid4().hex
        response = walk.submission(request_id, inputs)
        assert response.status_code == 422
        assert [(r["code"], r["reason"]) for r in response.json()["refusals"]] == [
            ("INPUTS_INVALID", reason) for reason in expected
        ]
        names = sorted(set(inputs) ^ {"topic"})
        assert all(
            name in item["why"]
            for name, item in zip(names, response.json()["refusals"], strict=True)
        )
        tenant = UUID(
            yaml.safe_load(Path(walk.env["MC_INSTALLATION_FILE"]).read_bytes())["tenant"]["id"]
        )
        missing = walk.request("run_show", {"run_id": str(uuid5(tenant, "run/" + request_id))})
        assert missing.json()["refusals"][0]["code"] == "RUN_NOT_FOUND"
        run_id = uuid5(tenant, "run/" + request_id)
        with database(walk.env) as conn:
            assert conn.execute(
                "SELECT EXISTS(SELECT FROM mission_control.run WHERE id=%s), "
                "EXISTS(SELECT FROM mission_control.effective_run_configuration WHERE run_id=%s), "
                "EXISTS(SELECT FROM mission_control.approval WHERE run_id=%s)",
                (run_id, run_id, run_id),
            ).fetchone() == (False, False, False)


def test_ac_12_sql_rules(walk):
    run_sql_parity(walk)


def test_ac_10_acting_for_and_revocation(walk):
    minted = install("--mint", "--agent", "build")
    principal = str(UUID(minted.stdout.strip()))
    bad = mint_credential(
        Path(walk.env["MC_ISSUER_KEY_FILE"]),
        walk.env["MC_ISSUER"],
        "agent:build",
        (walk.env["MC_ISSUER"], "nobody"),
        timedelta(hours=1),
    )
    first = walk.request("system_status", {}, token=bad)
    refused(first, 401, "UNAUTHENTICATED")
    replies = []
    for _ in range(2):
        result = missionctl("access", "revoke", "principal", "--principal-id", principal, "--json")
        assert result.returncode == 0, result.stdout + result.stderr
        replies.append(json.loads(result.stdout)["reply"])
    assert replies[0] == replies[1] and replies[0]["found"] and replies[0]["revoked_at"]
    file = profile_path(walk.env).with_name(f"{walk.env['MC_INSTALLATION']}-build.json")
    revoked = walk.request("system_status", {}, token=json.loads(file.read_bytes())["token"])
    assert refused(revoked, 401, "UNAUTHENTICATED") == first.json()["refusals"][0]
    log = (ROOT / "deployments/local/.generated/logs/api.log").read_text(errors="replace")
    for response, reason in [(first, "acting_for"), (revoked, "revoked")]:
        assert any(
            response.json()["request_id"] in line and reason in line for line in log.splitlines()
        )
    with database(walk.env) as conn:
        assert conn.execute(
            "SELECT outcome FROM mission_control.audit_row "
            "WHERE operation='access_revoke_principal' AND inputs->>'principal_id'=%s",
            (principal,),
        ).fetchall() == [("principal_revoked",)]
    before = file.read_bytes()
    remint = install("--mint", "--agent", "build")
    assert (
        remint.returncode == 1
        and json.loads(remint.stderr)["refusals"][0]["reason"] == "principal_revoked"
    )
    assert file.read_bytes() == before
