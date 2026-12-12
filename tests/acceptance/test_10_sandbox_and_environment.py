"""10 section 18.3. Secrets, the host ceiling and the check's clauses, through the real surfaces.

AC-1 walks the five operations through `missionctl` (the value on standard input, never an argument)
and then section 8's database cases (18.5, file 3). AC-2 walks the drafts the check refuses. The
other criteria are MCB-29's and MCB-30's; each is `not_built` until `built.toml` lists it. The
exit's walks, AC-3, AC-5, AC-6, AC-7, AC-9 and AC-11 b, are in `exit_walks.py`.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
from pathlib import Path
from uuid import UUID, uuid4

import pytest
import yaml
from tests.acceptance import exit_walks
from tests.acceptance.launch_sql_parity import _owner
from tests.acceptance.sandbox_contract_walk import run_sandbox_contract_walk
from tests.acceptance.support.receipts import note
from tests.acceptance.test_01_architecture import ROOT, console_script, read_env, run_dev
from tests.acceptance.test_03_manifest_and_compiler import compose, restart

from mission_control.adapters.postgres.scope import AsyncpgLoginPool, Scope
from mission_control.domain.surface.edge_types import TenantId

CRITERIA = (
    "AC-1",
    "AC-2",
    "AC-3",  # MCB-29/30: the proof of the step on the sandbox, through the exit.
    "AC-4",  # MCB-29: a locked sandbox.
    "AC-5",  # MCB-29: a prepared snapshot reused.
    "AC-6",  # MCB-29: a worker lost.
    "AC-7",  # MCB-30: an archived key at the exit.
    "AC-8",  # 08's AC-10 (walked in 08's file) and AC-11 (MCB-29).
    "AC-9",  # two tenants at once.
    "AC-10",  # a workspace snapshot: a conformance case, not a walk.
    "AC-11",  # MCB-30: LangSmith's sandbox provider.
    "AC-12",  # what has no sandbox.
)
MARKER = "sandbox-walk-marker-0001"  # every secret's value; checked against secret-patterns.toml


def secretctl(*args: str, value: str | None = None, refused: bool = False) -> dict:
    """`missionctl`, as a person runs it, with a secret's value on standard input."""
    done = subprocess.run(
        [console_script("missionctl"), *args, "--json"],
        cwd=ROOT, input=None if value is None else value + "\n", capture_output=True,
        text=True, encoding="utf-8", check=False, timeout=120,
    )  # fmt: skip
    assert (done.returncode != 0) == refused, (done.stdout, done.stderr)
    assert MARKER not in done.stdout and MARKER not in done.stderr
    envelope = json.loads(done.stdout)
    return envelope["refusals"][0] if refused else envelope["reply"]


def put_secret(name: str, hosts: list[str], request_id: str | None = None) -> dict:
    words = ["access", "secret", "put", "--name", name]
    for host in hosts:
        words += ["--hosts", host]
    if request_id:
        words += ["--request-id", request_id]
    return secretctl(*words, value=MARKER)


def scope_of(env: dict[str, str]) -> Scope:
    tenant = yaml.safe_load(Path(env["MC_INSTALLATION_FILE"]).read_bytes())["tenant"]
    return Scope(TenantId(UUID(tenant["id"])), tenant["application"])


async def stored(env: dict[str, str], names: list[str]) -> tuple[list, list]:
    """The `secret` rows and the audit rows of the names, read as `mc_owner` (18.3's "nowhere")."""
    admin = AsyncpgLoginPool("mc_owner", env["MC_DATABASE_URL_ADMIN"])
    try:
        async with _owner(admin, scope_of(env)) as connection:
            secrets = await connection.fetch(
                "SELECT name, state, sealed, hosts FROM mission_control.secret "
                "WHERE name = ANY($1::text[])", names)  # fmt: skip
            audits = await connection.fetch(
                "SELECT operation, outcome, request_id, inputs::text AS inputs "
                "FROM mission_control.audit_row WHERE inputs->>'name' = ANY($1::text[]) "
                "OR operation = 'access_host_ceiling_set' ORDER BY at", names)  # fmt: skip
    finally:
        await admin.close()
    return list(secrets), list(audits)


def listed() -> dict[str, dict]:
    page = secretctl("access", "secret", "list", "--limit", "100")
    found = {line["name"]: line for line in page["secrets"]}
    while page["page"]["next"]:
        after = page["page"]["next"]
        page = secretctl("access", "secret", "list", "--after", after, "--limit", "100")
        found |= {line["name"]: line for line in page["secrets"]}
    return found


def test_ac_1_secrets_and_the_ceiling() -> None:
    env = read_env()
    spare = f"ac_spare_{uuid4().hex[:8]}"
    before = listed()
    # 1. access_secret_put of fixture_key and of the spare; 3. the same request again.
    first = put_secret("fixture_key", ["keyed.fixture.test", "localhost"])
    assert first["created"] is ("fixture_key" not in before)
    assert first["hosts"] == ["keyed.fixture.test", "localhost"]
    request = f"ac1-{uuid4()}"
    assert put_secret(spare, ["*.fixture.test"], request)["created"] is True
    assert put_secret(spare, ["*.fixture.test"], request)["created"] is False
    # 2. access_secret_list: both active, with their hosts, and no value.
    now = listed()
    assert now["fixture_key"]["state"] == "active" and now[spare]["state"] == "active"
    assert now[spare]["hosts"] == ["*.fixture.test"]
    assert all(set(line) == {"name", "state", "hosts", "changed_at"} for line in now.values())
    # 4. access_host_ceiling_set and access_host_ceiling_show.
    ceiling = ["*.fixture.test", "*.example.com"]
    words = [w for host in ceiling for w in ("--hosts", host)]
    assert secretctl("access", "host", "ceiling", "set", *words)["hosts"] == ceiling
    assert secretctl("access", "host", "ceiling", "show")["hosts"] == ceiling
    # 5. access_secret_archive twice.
    for _ in range(2):
        archived = secretctl("access", "secret", "archive", "--name", spare)
        assert archived == {"name": spare, "state": "archived"}
    # A value never on the command line; a short value refused at the edge, naming the field.
    refusal = secretctl("access", "secret", "put", "--name", "x_short", "--hosts", "a.example.com",
                        value="short", refused=True)  # fmt: skip
    assert (refusal["code"], refusal["reason"]) == ("REQUEST_INVALID", "wrong_type")
    assert "`value`" in refusal["why"]
    secrets, audits = asyncio.run(stored(env, ["fixture_key", spare]))
    rows = {row["name"]: row for row in secrets}
    assert rows[spare]["state"] == "archived" and rows[spare]["sealed"] is None
    assert MARKER.encode() not in bytes(rows["fixture_key"]["sealed"])
    mine = [a for a in audits if json.loads(a["inputs"]).get("name") == spare]
    assert [a["outcome"] for a in mine] == ["secret_put", "secret_archived"]
    put_row = json.loads(mine[0]["inputs"])
    assert set(put_row) == {"name", "hosts", "sealed_length", "sealed_hash"}
    assert put_row["sealed_hash"].startswith("sha256:") and put_row["sealed_length"] >= 29
    assert any(a["outcome"] == "host_ceiling_set" for a in audits)
    assert all(MARKER not in a["inputs"] for a in audits)
    # 18.5: section 8's database cases, group by group.
    run_sandbox_contract_walk(env)
    assert secretctl("access", "host", "ceiling", "set", *words)["hosts"] == ceiling  # left `*`


def draft(change: dict) -> dict:
    """The proof stage's draft with one change, as `workflow_compose` returns it."""
    document = {
        "manifest_version": 1,
        "workflow": {
            "key": "ac-sandbox",
            "environment": {
                "provider": "provider:deep_agents@latest",
                "model": "model:default@1",
                "sandbox": {
                    "network": "networked",
                    "recipe": "default",
                    "grants": {
                        "hosts": ["keyed.fixture.test", "plain.fixture.test"],
                        "secrets": [
                            {"secret": "secret:fixture_key", "hosts": ["keyed.fixture.test"]}
                        ],
                    },
                },
            },
            "transfer": {"profile": "transfer_profile:standard@1"},
            "stages": [
                {
                    "key": "fetch",
                    "kind": "agent",
                    "instruction": "Fetch the keyed fixture host and report.",
                    "outputs": [{"name": "report", "form": "text"}],
                }
            ],
        },
    }
    sandbox = document["workflow"]["environment"]["sandbox"]
    grants = sandbox["grants"]
    if "secret" in change:
        grants["secrets"] = [change["secret"]]
    if "host" in change:
        grants["hosts"] = [*grants["hosts"], change["host"]]
    if "stage" in change:
        document["workflow"]["stages"][0].update(change["stage"])
    return compose(json.dumps(document).encode())


def holds(reply: dict, code: str, reason: str) -> None:
    """Offline validation's refusals, then the catalog check's when it ran."""
    refusals = [*reply["validate"]["refusals"], *(reply["check"] or {}).get("refusals", [])]
    found = [(r["code"], r["reason"], r["where"]) for r in refusals]
    assert any(c == code and r == reason and w.startswith("/workflow") for c, r, w in found), found


def test_ac_2_drafts_the_check_refuses() -> None:
    spare = f"ac_spare_{uuid4().hex[:8]}"
    put_secret("fixture_key", ["keyed.fixture.test", "localhost"])
    put_secret(spare, ["*.fixture.test"])
    secretctl("access", "secret", "archive", "--name", spare)
    secretctl(
        "access", "host", "ceiling", "set", "--hosts", "*.fixture.test", "--hosts", "*.example.com"
    )
    result = run_dev("restart", "api", "--set", "MC_OWN_HOSTS=own.fixture.test")
    assert result.returncode == 0, result.stderr
    try:
        # AC-2 a: each draft with one change, each finding at the stage's or the workflow's pointer.
        cases = [
            ({"secret": {"secret": "secret:ac_absent", "hosts": ["keyed.fixture.test"]}},
             "SECRET_NOT_GRANTABLE", "unknown"),
            ({"secret": {"secret": f"secret:{spare}", "hosts": ["keyed.fixture.test"]}},
             "SECRET_NOT_GRANTABLE", "archived"),
            ({"secret": {"secret": "secret:fixture_key", "hosts": ["plain.fixture.test"]}},
             "SECRET_NOT_GRANTABLE", "host_outside_secret"),
            ({"host": "api.other.org"}, "HOST_NOT_GRANTABLE", "ceiling"),
            ({"host": "own.fixture.test"}, "HOST_NOT_GRANTABLE", "mission_control"),
            ({"stage": {"environment": {"sandbox": {"network": "locked"}}}},
             "SANDBOX_INVALID", "locked_with_grants"),
        ]  # fmt: skip
        for change, code, reason in cases:
            reply = draft(change)
            holds(reply, code, reason)
            # A check starts no run: its receipt is the stored check result (MCB-37's named set).
            # A draft offline validation refuses is not checked, so it stores no check result.
            if reply["check"] is not None:
                checked = reply["check"]["check_result"]
                note(f"check_result:{checked}", f"workflow_compose refused {code}/{reason}")
        # AC-2 b: a vendor model item with no key is refused by 08's check of the body.
        path = ROOT / "tests/acceptance/data/10_sandbox_and_environment/vendor-no-key@1.yaml"
        refusal = secretctl("catalog", "put", str(path), refused=True)
        assert (refusal["code"], refusal["reason"], refusal["where"]) == (
            "ITEM_BODY_INVALID",
            "schema",
            "/key",
        ), refusal
        assert secretctl("access", "host", "ceiling", "set", "--hosts", "*")["hosts"] == ["*"]
    finally:
        restart()
    assert secretctl("access", "host", "ceiling", "show")["hosts"] == ["*"]


# ------------------------------------------------------------------- the exit's walks (MCB-30)


@pytest.fixture(scope="module")
def exit_fixture():
    """File 4, before the first criterion of issue 3 (18.3): the server, the exit and the work
    process restarted with the fixture settings, and all of it undone after the file."""
    with exit_walks.fixture_server() as fixture:
        yield fixture


def test_ac_3_the_proof_of_the_step(exit_fixture) -> None:
    exit_walks.ac_3(exit_fixture)


def test_ac_5_a_prepared_snapshot_reused(exit_fixture) -> None:
    exit_walks.ac_5()


def test_ac_6_a_worker_lost(exit_fixture) -> None:
    exit_walks.ac_6(exit_fixture)


def test_ac_7_an_archived_key_at_the_exit(exit_fixture) -> None:
    exit_walks.ac_7(exit_fixture)


def test_ac_9_two_tenants_at_once(exit_fixture) -> None:
    exit_walks.ac_9(exit_fixture)


def test_ac_11_b_langsmith_refused_while_documented() -> None:
    # Reported `not_built` (built.toml does not list AC-11) while LangSmith's network cells are
    # `documented`; the walk fails if the check lets the stage through.
    assert exit_walks.ac_11_b() in ("not_built", "passed")
