"""The acceptance walks of specification 01, the architecture (its 18.3).

Run by `./dev accept 01-architecture`, against the stack `./dev up` started, with the settings of
`deployments/local/.generated/local.env`. "The owner's credential" is the `token` of the
`missionctl` profile the installer wrote. Only the criteria `tests/acceptance/built.toml` lists are
walked; the others are `not_built` until the issue that closes them.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from collections.abc import Iterator, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
import psycopg
import pytest

from mission_control.adapters.local.local_issuer_keys import (
    generate_issuer_key,
    mint_credential,
    read_issuer_key,
)
from mission_control.release import RELEASE
from mission_control_db_contract.disposable import find_generated_folder, read_env_file

# 01's acceptance criteria, in the order of its 18.3. A literal: `./dev accept` reads it unimported.
CRITERIA = (
    "AC-1", "AC-2", "AC-3", "AC-4", "AC-5", "AC-6", "AC-7",
    "AC-8", "AC-9", "AC-10", "AC-11", "AC-12", "AC-13", "AC-14",
)  # fmt: skip

ROOT = Path(__file__).resolve().parents[2]
LOGINS = (
    "mc_api",
    "mc_decider",
    "mc_unit",
    "mc_dispatcher",
    "mc_views",
    "mc_drainer",
    "mc_ingress",
)
HEALTH = ("MC_API_BIND", "MC_INGRESS_BIND", "MC_SCHEDULER_HEALTH_BIND", "MC_WORK_HEALTH_BIND")
HASH = re.compile(r"^sha256:[0-9a-f]{64}$")
# How long an entry point started with the database stopped may take to refuse (AC-10).
PROCESS_SECONDS = 60
SUMMARY = (
    "Report this Mission Control's release, the oldest client it serves, and which stores it can "
    "reach."
)


def read_env() -> dict[str, str]:
    return read_env_file(find_generated_folder(ROOT) / "local.env")


def run_dev(*args: str) -> subprocess.CompletedProcess[str]:
    """`./dev`, through its shim, as a session runs it."""
    command = ["sh", "./dev"] if shutil.which("sh") else ["pwsh", "-NoProfile", "-File", "dev.ps1"]
    return subprocess.run(
        [*command, *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
        errors="replace", check=False,
    )  # fmt: skip


def profile_path(env: Mapping[str, str]) -> Path:
    """The owner's `missionctl` profile as 5.8 states it: `<home>/.missionctl/<installation>.json`,
    `<home>` the user's home directory as the platform gives it."""
    return Path.home() / ".missionctl" / f"{env['MC_INSTALLATION']}.json"


def owner_token(env: Mapping[str, str]) -> str:
    return str(json.loads(profile_path(env).read_text(encoding="utf-8"))["token"])


def api(env: Mapping[str, str]) -> str:
    return env["MC_API_URL"]


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def show_status(env: Mapping[str, str], **headers: str) -> httpx.Response:
    return httpx.post(f"{api(env)}/v1/reads/system_status", headers=headers, timeout=30)


def mcp(env: Mapping[str, str], message: dict[str, Any], token: str | None) -> httpx.Response:
    headers = {"Accept": "application/json, text/event-stream"}
    if token is not None:
        headers.update(bearer(token))
    return httpx.post(f"{api(env)}/mcp", json=message, headers=headers, timeout=60)


def console_script(name: str) -> str:
    """A console script of `[project.scripts]`, as the environment installed it (18.1: as a
    person runs it)."""
    found = shutil.which(name, path=str(Path(sys.executable).parent))
    assert found is not None, f"the console script {name} is not installed: uv sync"
    return found


def missionctl(*args: str, home: Path | None = None) -> subprocess.CompletedProcess[str]:
    """`missionctl`, as a person runs it; `home` stands for the user's home directory."""
    environment = {**os.environ, "PYTHONUTF8": "1"}
    if home is not None:
        environment.update({"HOME": str(home), "USERPROFILE": str(home)})
    return subprocess.run(
        [console_script("missionctl"), *args],
        cwd=ROOT, env=environment, capture_output=True, text=True, encoding="utf-8",
        errors="replace", check=False, timeout=120,
    )  # fmt: skip


def held_contract_version(env: Mapping[str, str]) -> str:
    """`contract_version()`, read on the admin connection as `mc_installation`."""
    with psycopg.connect(env["MC_DATABASE_URL_ADMIN"], autocommit=True) as connection:
        connection.execute("SET ROLE mc_installation")
        row = connection.execute("SELECT mission_control.contract_version()").fetchone()
    assert row is not None
    return str(row[0])


def assert_unauthenticated(document: Mapping[str, Any], what: str) -> None:
    assert document["request_id"], document
    assert "reply" not in document, document
    (refusal,) = document["refusals"]
    assert refusal["code"] == "UNAUTHENTICATED", refusal
    assert refusal["kind"] == "needs_person", refusal
    assert refusal["retry_safe"] is False, refusal
    assert refusal["see"] == "refusal:UNAUTHENTICATED", refusal
    assert refusal["what"].startswith(f"{what}: "), refusal


@pytest.fixture(scope="module")
def env() -> Mapping[str, str]:
    return read_env()


@pytest.fixture
def empty_home() -> Iterator[Path]:
    with tempfile.TemporaryDirectory(prefix="mc-home-") as folder:
        yield Path(folder)


def test_ac_1_dev_up_on_an_empty_database() -> None:
    # Step 1: `./dev up --fresh`: the services, the installer, the four processes.
    done = run_dev("up", "--fresh")
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout)["processes"] == ["api", "scheduler", "work", "ingress"]
    env = read_env()
    # Step 2: each health check answers 200.
    for setting in HEALTH:
        answered = httpx.get(f"http://{env[setting]}/healthz", timeout=5)
        assert answered.status_code == 200, setting
    # Step 3: the schema, the roles and logins, the tenant of the seed file.
    seed = (find_generated_folder(ROOT) / "installation.yaml").read_text(encoding="utf-8")
    fields = {
        key.strip(): value.strip()
        for key, _, value in (line.partition(":") for line in seed.splitlines())
        if value.strip()
    }
    with psycopg.connect(env["MC_DATABASE_URL_ADMIN"], autocommit=True) as connection:
        owner = connection.execute(
            "SELECT pg_get_userbyid(nspowner) FROM pg_namespace WHERE nspname = 'mission_control'"
        ).fetchone()
        assert owner == ("mc_owner",)
        roles = {name for (name,) in connection.execute("SELECT rolname FROM pg_roles").fetchall()}
        assert {"mc_owner", "mc_installation", *LOGINS} <= roles
        connection.execute("SET ROLE mc_installation")
        tenants = connection.execute(
            "SELECT id, application, slug FROM mission_control.tenant"
        ).fetchall()
    assert tenants == [(UUID(fields["id"]), fields["application"], fields["slug"])]
    # Step 4: the private key, the key set, and the owner's profile, its `server` MC_API_URL.
    assert Path(env["MC_ISSUER_KEY_FILE"]).is_file()
    assert Path(env["MC_ISSUER_JWKS"]).is_file()
    profile = profile_path(env)
    assert json.loads(profile.read_text(encoding="utf-8"))["server"] == env["MC_API_URL"]
    if os.name == "posix":
        assert profile.stat().st_mode & 0o077 == 0


def assert_show_status_reply(env: Mapping[str, str], answered: httpx.Response) -> None:
    """AC-2's clauses for one answer of `system_status` through the API."""
    assert answered.status_code == 200, answered.text
    assert answered.headers["MC-Release"] == RELEASE
    document = answered.json()
    assert set(document) == {"request_id", "reply"}
    assert document["request_id"] == answered.headers["MC-Request-Id"]
    reply = document["reply"]
    assert reply["release"] == RELEASE
    assert HASH.match(reply["registry_hash"]), reply
    assert reply["contract_version"] == held_contract_version(env)
    assert reply["reachable"] == {"database": True, "temporal": True, "object_storage": True}
    assert reply["production"] is False


def test_ac_2_show_status_through_the_api(env: Mapping[str, str]) -> None:
    token = owner_token(env)
    first = show_status(env, **bearer(token))
    chosen = "walk-ac-2.request:1"
    second = show_status(env, **bearer(token), **{"MC-Request-Id": chosen})
    for answered in (first, second):
        assert_show_status_reply(env, answered)
    assert UUID(first.json()["request_id"]).version == 7
    assert second.json()["request_id"] == chosen
    # Step 3: the scheduler and the work process answer nothing but their health check.
    for setting in ("MC_SCHEDULER_HEALTH_BIND", "MC_WORK_HEALTH_BIND"):
        address = f"http://{env[setting]}"
        assert httpx.post(f"{address}/v1/reads/system_status", timeout=5).status_code == 404
        assert httpx.get(f"{address}/", timeout=5).status_code == 404


def test_ac_3_show_status_through_the_mcp_server_and_missionctl(env: Mapping[str, str]) -> None:
    token = owner_token(env)
    through_api = show_status(env, **bearer(token)).json()["reply"]
    # Step 1: a call of the tool, with no earlier request on the connection.
    call = {"name": "system_status", "arguments": {}}
    answered = mcp(env, {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": call}, token)
    assert answered.status_code == 200, answered.text
    assert "mcp-session-id" not in answered.headers
    result = answered.json()["result"]
    assert result["isError"] is False
    document = result["structuredContent"]
    assert set(document) == {"request_id", "reply"}
    assert document["reply"] == through_api
    # Step 2: `missionctl system status --json`, with the profile AC-1 wrote.
    done = missionctl("system", "status", "--json")
    assert done.returncode == 0, done.stdout + done.stderr
    printed = json.loads(done.stdout)
    assert set(printed) == {"request_id", "reply"}
    assert printed["reply"] == through_api


def test_ac_4_the_mcp_tool_list_with_the_owners_credential(env: Mapping[str, str]) -> None:
    answered = mcp(env, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, owner_token(env))
    assert answered.status_code == 200, answered.text
    tools = {tool["name"]: tool for tool in answered.json()["result"]["tools"]}
    tool = tools["system_status"]
    assert tool["_meta"]["group"] == "system"
    # The description begins with the summary, then says when to use the tool (U18).
    assert tool["description"].startswith(SUMMARY)
    schema = tool["inputSchema"]
    assert schema["properties"] == {
        "request_id": {
            "type": "string",
            "description": "Optional. Reuse it to repeat a call safely.",
        }
    }
    assert schema["required"] == []
    assert tool["annotations"]["readOnlyHint"] is True
    assert "outputSchema" not in tool


def test_ac_5_no_credential_on_each_surface(env: Mapping[str, str], empty_home: Path) -> None:
    # Step 1: the API.
    answered = show_status(env)
    assert answered.status_code == 401
    assert_unauthenticated(answered.json(), "system_status")
    # Step 2: the MCP server, a list of the tools then a call, each answered on the transport.
    listed = mcp(env, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, None)
    assert listed.status_code == 401
    assert_unauthenticated(listed.json(), "tools/list")
    call = {"name": "system_status", "arguments": {}}
    called = mcp(env, {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": call}, None)
    assert called.status_code == 401
    assert "result" not in called.json()
    assert_unauthenticated(called.json(), "system_status")
    # Step 3: `missionctl` with a home that holds no profile.
    done = missionctl("system", "status", "--json", home=empty_home)
    assert done.returncode == 3, done.stdout + done.stderr
    assert_unauthenticated(json.loads(done.stdout), "missionctl")


# ------------------------------------------------------------------------- AC-6 to AC-14


def read_seed_subject() -> str:
    seed = (find_generated_folder(ROOT) / "installation.yaml").read_text(encoding="utf-8")
    for line in seed.splitlines():
        key, _, value = line.strip().partition(":")
        if key == "subject":
            return value.strip()
    raise AssertionError("the seed file names no owner.subject")


def api_log_lines(request_id: str) -> list[dict[str, Any]]:
    """The API process's log lines that are JSON and name `request_id`."""
    found = []
    log = find_generated_folder(ROOT) / "logs" / "api.log"
    for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
        if request_id not in line:
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict) and record.get("request_id") == request_id:
            found.append(record)
    return found


def stack_module() -> Any:
    """`tools/dev/stack.py`, whose compose and process helpers the walks of AC-9 and AC-10 use."""
    sys.path.insert(0, str(ROOT / "tools" / "dev"))
    import stack

    return stack


def without_request_id(document: Mapping[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in document.items() if key != "request_id"}


def test_ac_6_a_credential_of_another_key_and_one_that_expired(env: Mapping[str, str]) -> None:
    issuer = env.get("MC_ISSUER") or f"mc:{env['MC_INSTALLATION']}"
    subject = read_seed_subject()
    now = datetime.now(UTC)
    # Step 1: a key pair of the walk's own, the owner's claims.
    stranger = mint_credential(generate_issuer_key(), issuer, subject, now, timedelta(hours=1))
    # Step 2: the issuer's key, an `exp` in the past.
    issuer_key = read_issuer_key(Path(env["MC_ISSUER_KEY_FILE"]))
    expired = mint_credential(
        issuer_key, issuer, subject, now - timedelta(hours=2), timedelta(hours=1)
    )
    answers = [show_status(env, **bearer(token)) for token in (stranger, expired)]
    for answered in answers:
        assert answered.status_code == 401, answered.text
        assert_unauthenticated(answered.json(), "system_status")
    first, second = (answered.json() for answered in answers)
    assert without_request_id(first) == without_request_id(second)
    reasons = []
    for document in (first, second):
        lines: list[dict[str, Any]] = []
        for _ in range(20):
            lines = api_log_lines(document["request_id"])
            if lines:
                break
            time.sleep(0.25)
        (line,) = (record for record in lines if record.get("event") == "credential_refused")
        reasons.append(line["reason"])
    assert reasons[0] != reasons[1], reasons


def test_ac_7_an_unknown_name_the_wrong_modes_path_and_an_unknown_command(
    env: Mapping[str, str],
) -> None:
    token = owner_token(env)
    for path, reason in (
        ("/v1/reads/no_such_operation", "no_such_name"),
        ("/v1/acts/system_status", "wrong_mode"),
    ):
        answered = httpx.post(f"{api(env)}{path}", headers=bearer(token), timeout=30)
        assert answered.status_code == 404, answered.text
        (refusal,) = answered.json()["refusals"]
        assert (refusal["code"], refusal["reason"]) == ("OPERATION_UNKNOWN", reason)
    done = missionctl("no_such_operation", "--json")
    assert done.returncode == 1, done.stdout + done.stderr
    (refusal,) = json.loads(done.stdout)["refusals"]
    assert refusal["code"] == "OPERATION_UNKNOWN"


def test_ac_8_an_unknown_field_and_an_unknown_flag(env: Mapping[str, str]) -> None:
    answered = httpx.post(
        f"{api(env)}/v1/reads/system_status",
        headers=bearer(owner_token(env)),
        json={"verbose": True},
        timeout=30,
    )
    assert answered.status_code == 400, answered.text
    (refusal,) = answered.json()["refusals"]
    assert (refusal["code"], refusal["reason"]) == ("REQUEST_INVALID", "unknown_field")
    assert "`verbose`" in refusal["why"]
    done = missionctl("system", "status", "--verbose", "--json")
    assert done.returncode == 1, done.stdout + done.stderr
    (refusal,) = json.loads(done.stdout)["refusals"]
    assert (refusal["code"], refusal["reason"]) == ("REQUEST_INVALID", "unknown_field")
    assert "`--verbose`" in refusal["why"]


def test_ac_9_the_database_stopped_then_started_again(env: Mapping[str, str]) -> None:
    stack = stack_module()
    token = owner_token(env)
    stack.compose("stop", "postgres")
    try:
        # Step 1: the database stopped. From build step 2 the verifier reads the principal row from
        # the database, so the call is refused before the handler (18.3, AC-9; 5.4).
        answered = show_status(env, **bearer(token))
        assert answered.status_code == 503, answered.text
        refusal = answered.json()["refusals"][0]
        assert (refusal["code"], refusal["reason"]) == ("STORE_UNAVAILABLE", "database"), refusal
        assert answered.headers.get("Retry-After"), dict(answered.headers)
    finally:
        stack.compose("start", "postgres")
    # Step 2: until the database is reachable again, at most 30 seconds (a starting value); a
    # refusal while PostgreSQL starts is the same 503.
    deadline = time.monotonic() + 30
    reply = {}
    while time.monotonic() < deadline:
        answered = show_status(env, **bearer(token))
        assert answered.status_code in (200, 503), answered.text
        if answered.status_code == 200:
            reply = answered.json()["reply"]
            if reply["reachable"]["database"]:
                break
        time.sleep(1)
    assert reply["reachable"]["database"] is True, reply
    assert reply["contract_version"] is not None


def test_ac_10_a_process_started_with_the_database_stopped(env: Mapping[str, str]) -> None:
    stack = stack_module()
    # Step 1: the four processes and the compose service `postgres` stopped.
    for process in stack.PROCESSES:
        stack.stop_process(process)
    stack.compose("stop", "postgres")
    try:
        # Step 2: each entry point alone, with the settings of local.env.
        for process, (module, bind_setting) in stack.PROCESSES.items():
            started = subprocess.Popen(
                [sys.executable, "-X", "utf8", "-m", module],
                cwd=ROOT, env={**os.environ, **env}, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
            )  # fmt: skip
            healthy = False
            deadline = time.monotonic() + PROCESS_SECONDS
            while started.poll() is None:
                if time.monotonic() > deadline:
                    started.kill()
                    pytest.fail(f"{process} did not exit within {PROCESS_SECONDS} seconds")
                try:
                    reply = httpx.get(f"http://{env[bind_setting]}/healthz", timeout=1)
                    healthy = healthy or reply.status_code == 200
                except httpx.HTTPError:
                    pass
                time.sleep(0.1)
            _, stderr = started.communicate(timeout=60)
            assert started.returncode == 1, (process, stderr)
            assert not healthy, process
            lines = [line for line in stderr.splitlines() if line.startswith("{")]
            (document,) = (json.loads(line) for line in lines if '"refusals"' in line)
            (refusal,) = document["refusals"]
            assert (refusal["code"], refusal["reason"]) == ("STORE_UNAVAILABLE", "database")
            assert re.search(
                r"The login `mc_[a-z]+` could not reach the database\.", refusal["why"]
            )
            assert refusal["what"].startswith(f"{process}: ")
    finally:
        # Step 3: the stack again, for the walks after this one.
        done = run_dev("up")
        assert done.returncode == 0, done.stderr
    for setting in HEALTH:
        assert httpx.get(f"http://{env[setting]}/healthz", timeout=5).status_code == 200


def test_ac_11_the_contract_check_on_the_database_ac_1_built() -> None:
    done = run_dev("check", "contract")
    assert done.returncode == 0, done.stdout + done.stderr
    assert done.stdout.strip() == "", done.stdout


def test_ac_12_transactions_bound_to_no_tenant_and_to_another(env: Mapping[str, str]) -> None:
    with psycopg.connect(env["MC_DATABASE_URL_ADMIN"]) as connection:
        connection.execute("SET ROLE mc_installation")
        (tenant_a,) = connection.execute("SELECT id FROM mission_control.tenant").fetchone() or (
            None,
        )
        connection.rollback()
    assert tenant_a is not None
    tenant_b = uuid.uuid4()
    insert = (
        "INSERT INTO mission_control.tenant (id, application, slug)"
        " VALUES (%s, 'ai-engineer', 'walk-ac-12')"
    )

    def attempt(bind: UUID | None, statement: str, *params: Any) -> tuple[str, str] | None:
        """One transaction as mc_owner, rolled back at its end: the SQLSTATE it failed with and
        the error's message."""
        with psycopg.connect(env["MC_DATABASE_URL_ADMIN"]) as connection:
            try:
                connection.execute("SET ROLE mc_owner")
                if bind is not None:
                    connection.execute("SELECT set_config('mc.tenant_id', %s, true)", (str(bind),))
                connection.execute(statement, params)
            except psycopg.Error as error:
                return str(error.sqlstate), str(error.diag.message_primary)
            finally:
                connection.rollback()
        return None

    unbound = ("MC001", "tenant_unbound")
    assert attempt(None, insert, tenant_b) == unbound
    assert attempt(None, "SELECT * FROM mission_control.tenant") == unbound
    refused = attempt(tenant_a, insert, tenant_b)
    assert refused is not None and refused[0] == "42501", refused
    assert refused[1].startswith("new row violates row-level security policy"), refused


def read_installation(env: Mapping[str, str]) -> dict[str, Any]:
    """AC-13 step 2: the roles, their attributes (but their passwords) and memberships; the
    schema's objects, their owners, grants and row-level security; columns, constraints and
    policies; the functions with their grants, owners, attributes and bodies; the tenant rows; and
    the bytes of the key file, the key set and the profile."""
    with psycopg.connect(env["MC_DATABASE_URL_ADMIN"], autocommit=True) as connection:
        roles = connection.execute(
            "SELECT rolname, rolsuper, rolinherit, rolcreaterole, rolcreatedb, rolcanlogin,"
            " rolbypassrls, rolreplication, rolconnlimit, rolvaliduntil::text FROM pg_roles"
            " WHERE rolname LIKE 'mc\\_%' ORDER BY rolname"
        ).fetchall()
        role_settings = connection.execute(
            "SELECT pg_get_userbyid(s.setrole), s.setdatabase, s.setconfig::text"
            " FROM pg_db_role_setting s ORDER BY 1, 2"
        ).fetchall()
        default_acls = connection.execute(
            "SELECT pg_get_userbyid(defaclrole), defaclnamespace::regnamespace::text,"
            " defaclobjtype, defaclacl::text FROM pg_default_acl ORDER BY 1, 2, 3"
        ).fetchall()
        memberships = connection.execute(
            "SELECT pg_get_userbyid(roleid), pg_get_userbyid(member), admin_option,"
            " inherit_option, set_option FROM pg_auth_members"
            " WHERE pg_get_userbyid(roleid) LIKE 'mc\\_%' OR pg_get_userbyid(member) LIKE 'mc\\_%'"
            " ORDER BY 1, 2"
        ).fetchall()
        objects = connection.execute(
            "SELECT c.relname, c.relkind, c.relacl::text, c.relrowsecurity,"
            " c.relforcerowsecurity, pg_get_userbyid(c.relowner) FROM pg_class c"
            " JOIN pg_namespace n ON n.oid = c.relnamespace"
            " WHERE n.nspname = 'mission_control' ORDER BY 1"
        ).fetchall()
        columns = connection.execute(
            "SELECT table_name, column_name, data_type, is_nullable, column_default"
            " FROM information_schema.columns WHERE table_schema = 'mission_control'"
            " ORDER BY 1, 2"
        ).fetchall()
        constraints = connection.execute(
            "SELECT c.conrelid::regclass::text, c.conname, pg_get_constraintdef(c.oid)"
            " FROM pg_constraint c JOIN pg_namespace n ON n.oid = c.connamespace"
            " WHERE n.nspname = 'mission_control' ORDER BY 1, 2"
        ).fetchall()
        policies = connection.execute(
            "SELECT tablename, policyname, permissive, roles::text, cmd, qual, with_check"
            " FROM pg_policies WHERE schemaname = 'mission_control' ORDER BY 1, 2"
        ).fetchall()
        functions = connection.execute(
            "SELECT p.oid::regprocedure::text, p.proacl::text, pg_get_userbyid(p.proowner),"
            " p.prosecdef, p.proconfig::text, p.provolatile, md5(p.prosrc)"
            " FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace"
            " WHERE n.nspname = 'mission_control' ORDER BY 1"
        ).fetchall()
        schema = connection.execute(
            "SELECT nspacl::text, pg_get_userbyid(nspowner) FROM pg_namespace"
            " WHERE nspname = 'mission_control'"
        ).fetchall()
        connection.execute("SET ROLE mc_installation")
        tenants = connection.execute(
            "SELECT id, application, slug FROM mission_control.tenant ORDER BY id"
        ).fetchall()
    return {
        "roles": roles,
        "role_settings": role_settings,
        "default_acls": default_acls,
        "memberships": memberships,
        "objects": objects,
        "columns": columns,
        "constraints": constraints,
        "policies": policies,
        "functions": functions,
        "schema": schema,
        "tenants": tenants,
        "key": Path(env["MC_ISSUER_KEY_FILE"]).read_bytes(),
        "key_set": Path(env["MC_ISSUER_JWKS"]).read_bytes(),
        "profile": profile_path(env).read_bytes(),
    }


def run_installer(env: Mapping[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [console_script("mission-control"), "install", *args],
        cwd=ROOT, env={**os.environ, **env, "PYTHONUTF8": "1"}, capture_output=True, text=True,
        encoding="utf-8", errors="replace", check=False, timeout=300,
    )  # fmt: skip


def test_ac_13_the_installer_run_a_second_time_then_with_mint(env: Mapping[str, str]) -> None:
    # Step 1: the admin role is no superuser.
    with psycopg.connect(env["MC_DATABASE_URL_ADMIN"], autocommit=True) as connection:
        row = connection.execute(
            "SELECT rolsuper FROM pg_roles WHERE rolname = current_user"
        ).fetchone()
    assert row == (False,)
    # Steps 2 and 3: a second plain run changes nothing that exists.
    before = read_installation(env)
    done = run_installer(env)
    assert done.returncode == 0, done.stderr
    assert read_installation(env) == before
    # Each login's password is the one its setting holds: each login connects with its URL.
    for login in LOGINS:
        url = env[f"MC_DATABASE_URL_{login.removeprefix('mc_').upper()}"]
        with psycopg.connect(url, connect_timeout=5) as connection:
            assert connection.execute("SELECT current_user").fetchone() == (login,)
    # Step 4: --mint writes a new token into the profile, and nothing else changes.
    time.sleep(1.1)  # a credential's `iat` counts seconds: the new one is another
    done = run_installer(env, "--mint")
    assert done.returncode == 0, done.stderr
    after = read_installation(env)
    profile_before = json.loads(before.pop("profile"))
    profile_after = json.loads(after.pop("profile"))
    assert after == before
    assert profile_after["server"] == profile_before["server"]
    assert profile_after["token"] != profile_before["token"]
    assert set(profile_after) == {"kind", "server", "token"}
    assert profile_after["kind"] == "owner"
    # AC-2 with the new token: both of its calls, every clause.
    token = profile_after["token"]
    first = show_status(env, **bearer(token))
    second = show_status(env, **bearer(token), **{"MC-Request-Id": "walk-ac-13.request:1"})
    for answered in (first, second):
        assert_show_status_reply(env, answered)
    assert UUID(first.json()["request_id"]).version == 7
    assert second.json()["request_id"] == "walk-ac-13.request:1"


def test_ac_14_the_skills_generated_entries_and_the_tool_descriptions(
    env: Mapping[str, str],
) -> None:
    # Step 1: the file `./dev docs` writes from the registry with `skill_entries` (MCB-6).
    entries = json.loads(
        (ROOT / "skills" / "mission-control" / "entries.json").read_text(encoding="utf-8")
    )
    listed = entries["entries"] if isinstance(entries, dict) else entries
    by_name = {entry["name"]: entry for entry in listed}
    assert by_name["system_status"]["command_line"] == "missionctl system status"
    assert all(entry["command_line"].startswith("missionctl ") for entry in listed)
    # Step 2: the tool descriptions of AC-4's list.
    answered = mcp(env, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, owner_token(env))
    for tool in answered.json()["result"]["tools"]:
        assert "missionctl" not in tool["description"]
