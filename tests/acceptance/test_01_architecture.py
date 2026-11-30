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
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
import psycopg
import pytest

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
SUMMARY = (
    "Report this Mission Control's release, the oldest client it serves, and which stores it can "
    "reach."
)
RELEASE = "dev"  # a working tree's `release.py`, which `./dev cut release` alone writes


def read_env() -> dict[str, str]:
    return read_env_file(find_generated_folder(ROOT) / "local.env")


def run_dev(*args: str) -> subprocess.CompletedProcess[str]:
    """`./dev`, through its shim, as a session runs it."""
    command = ["sh", "./dev"] if shutil.which("sh") else ["pwsh", "-NoProfile", "-File", "dev.ps1"]
    return subprocess.run(
        [*command, *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
        errors="replace", check=False,
    )  # fmt: skip


def profile_path(env: Mapping[str, str], home: Path | None = None) -> Path:
    return (home or Path.home()) / ".missionctl" / f"{env['MC_INSTALLATION']}.json"


def owner_token(env: Mapping[str, str]) -> str:
    return str(json.loads(profile_path(env).read_text(encoding="utf-8"))["token"])


def api(env: Mapping[str, str]) -> str:
    return env["MC_API_URL"]


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def show_status(env: Mapping[str, str], **headers: str) -> httpx.Response:
    return httpx.post(f"{api(env)}/v1/reads/show_status", headers=headers, timeout=30)


def mcp(env: Mapping[str, str], message: dict[str, Any], token: str | None) -> httpx.Response:
    headers = {"Accept": "application/json, text/event-stream"}
    if token is not None:
        headers.update(bearer(token))
    return httpx.post(f"{api(env)}/mcp", json=message, headers=headers, timeout=60)


def missionctl(*args: str, home: Path | None = None) -> subprocess.CompletedProcess[str]:
    """`missionctl`, as a person runs it; `home` stands for the user's home directory."""
    environment = dict(os.environ)
    if home is not None:
        environment.update({"HOME": str(home), "USERPROFILE": str(home)})
    return subprocess.run(
        [sys.executable, "-X", "utf8", "-m", "mission_control.interfaces.cli", *args],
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


def test_ac_2_show_status_through_the_api(env: Mapping[str, str]) -> None:
    token = owner_token(env)
    first = show_status(env, **bearer(token))
    chosen = "walk-ac-2.request:1"
    second = show_status(env, **bearer(token), **{"MC-Request-Id": chosen})
    for answered in (first, second):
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
    assert UUID(first.json()["request_id"]).version == 7
    assert second.json()["request_id"] == chosen
    # Step 3: the scheduler and the work process answer nothing but their health check.
    for setting in ("MC_SCHEDULER_HEALTH_BIND", "MC_WORK_HEALTH_BIND"):
        address = f"http://{env[setting]}"
        assert httpx.post(f"{address}/v1/reads/show_status", timeout=5).status_code == 404
        assert httpx.get(f"{address}/", timeout=5).status_code == 404


def test_ac_3_show_status_through_the_mcp_server_and_missionctl(env: Mapping[str, str]) -> None:
    token = owner_token(env)
    through_api = show_status(env, **bearer(token)).json()["reply"]
    # Step 1: a call of the tool, with no earlier request on the connection.
    call = {"name": "show_status", "arguments": {}}
    answered = mcp(env, {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": call}, token)
    assert answered.status_code == 200, answered.text
    assert "mcp-session-id" not in answered.headers
    result = answered.json()["result"]
    assert result["isError"] is False
    document = result["structuredContent"]
    assert set(document) == {"request_id", "reply"}
    assert document["reply"] == through_api
    # Step 2: `missionctl show_status --json`, with the profile AC-1 wrote.
    done = missionctl("show_status", "--json")
    assert done.returncode == 0, done.stdout + done.stderr
    printed = json.loads(done.stdout)
    assert set(printed) == {"request_id", "reply"}
    assert printed["reply"] == through_api


def test_ac_4_the_mcp_tool_list_with_the_owners_credential(env: Mapping[str, str]) -> None:
    answered = mcp(env, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, owner_token(env))
    assert answered.status_code == 200, answered.text
    tools = {tool["name"]: tool for tool in answered.json()["result"]["tools"]}
    tool = tools["show_status"]
    assert tool["_meta"]["group"] == "find_and_author"
    assert tool["description"] == SUMMARY
    assert len(tool["description"]) <= 500
    schema = tool["inputSchema"]
    assert schema["properties"] == {"request_id": {"type": "string"}}
    assert schema["required"] == []


def test_ac_5_no_credential_on_each_surface(env: Mapping[str, str], empty_home: Path) -> None:
    # Step 1: the API.
    answered = show_status(env)
    assert answered.status_code == 401
    assert_unauthenticated(answered.json(), "show_status")
    # Step 2: the MCP server, a list of the tools then a call, each answered on the transport.
    listed = mcp(env, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, None)
    assert listed.status_code == 401
    assert_unauthenticated(listed.json(), "tools/list")
    call = {"name": "show_status", "arguments": {}}
    called = mcp(env, {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": call}, None)
    assert called.status_code == 401
    assert "result" not in called.json()
    assert_unauthenticated(called.json(), "show_status")
    # Step 3: `missionctl` with a home that holds no profile.
    done = missionctl("show_status", "--json", home=empty_home)
    assert done.returncode == 3, done.stdout + done.stderr
    assert_unauthenticated(json.loads(done.stdout), "missionctl")
