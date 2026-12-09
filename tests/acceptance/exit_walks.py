"""10, 18.3: the exit's walks (MCB-30), run by `test_10_sandbox_and_environment.py` (file 1).

The fixture server (file 4) runs in a container of the exit's image on the internal network
`mc-fixture`, whose only other member is the exit; the exit and the work process are restarted
with the fixture settings, and every later restart of either repeats them (L-35, L-36). The
fixture authority is made in a folder of the walk's own and copied only into
`deployments/local/.generated/exit-fixture/`, never committed (L-33).

Every secret's value is the marker; "the marker is nowhere" is read from the record, the stage's
configuration, the plan, the replies and the four tables but `secret.sealed`.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

import yaml
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from tests.acceptance.test_01_architecture import (
    ROOT,
    console_script,
    missionctl,
    read_env,
    run_dev,
)
from tests.acceptance.test_03_manifest_and_compiler import check
from tests.acceptance.test_04_launch import database

from mission_control_db_contract.disposable import find_generated_folder

MARKER = "sandbox-walk-marker-0001"
FIXTURES = ROOT / "tests/conformance/fixtures"
EXIT_IMAGE = "mission-control-exit:local"
FIXTURE_NETWORK = "mc-fixture"
FIXTURE_SERVER = "mc-fixture-server"
HOSTS = ("keyed.fixture.test", "plain.fixture.test")
# Inside the exit's container, compose mounts `.generated/exit-fixture/` here.
EXIT_FIXTURE_AUTHORITY = "/run/secrets/exit-fixture/authority.pem"
IMAGE = (
    "python:3.13-slim-bookworm"
    "@sha256:f0fa218d5b06f9b9235024fa061cde2cb141f726de52134471053d2d9b5324a3"
)
RECIPE = {"image": IMAGE, "setup": ["mkdir -p /workspace/notes"]}


def changed_recipe() -> dict:
    """A recipe no earlier walk built: AC-5's changed recipe builds exactly once."""
    return {"image": IMAGE, "setup": [f"mkdir -p /workspace/notes /workspace/d{uuid4().hex[:8]}"]}


KEYED_HASH = hashlib.sha256(f"Bearer {MARKER}".encode()).hexdigest()
USAGE = {"input_tokens": 10, "output_tokens": 10}


def fetch(url: str) -> str:
    """The fetch file's command: a response's body, or the error (18.3, "The fetch file")."""
    return (
        'python3 -c "import sys,urllib.request as u,urllib.error as e\n'
        f"try:\n print(u.urlopen('{url}',timeout=30).read().decode())\n"
        "except e.HTTPError as x:\n print(x.code, x.reason, x.read().decode())\n"
        'except Exception as x:\n print(type(x).__name__, x)"'
    )


# --------------------------------------------------------------------------------- commands


def docker(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    done = subprocess.run(["docker", *args], capture_output=True, text=True, encoding="utf-8",
                          errors="replace", check=False)  # fmt: skip
    if check:
        assert done.returncode == 0, (args, done.stderr)
    return done


def command(*args: object, refused: bool = False) -> dict:
    result = missionctl(*map(str, args), "--json")
    assert (result.returncode != 0) == refused, (result.stdout, result.stderr)
    assert MARKER not in result.stdout and MARKER not in result.stderr
    envelope = json.loads(result.stdout)
    return envelope["refusals"][0] if refused else envelope["reply"]


def dev(*args: str) -> dict:
    done = run_dev(*args)
    assert done.returncode == 0, (args, done.stdout, done.stderr)
    assert MARKER not in done.stdout
    return json.loads(done.stdout) if done.stdout.strip().startswith("{") else {}


def exit_container(env: dict[str, str]) -> str:
    return env.get("MC_SANDBOX_EXIT_CONTAINER") or "mc-exit"


# ------------------------------------------------------------------------- the fixture server


def _authority(folder: Path) -> None:
    """An authority of the walk's own and a certificate for the two fixture hosts."""
    now = dt.datetime.now(dt.UTC)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "mc fixture authority")])
    ca = (
        x509.CertificateBuilder().subject_name(ca_name).issuer_name(ca_name)
        .public_key(ca_key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=7))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), False)
        .add_extension(
            x509.KeyUsage(digital_signature=True, content_commitment=False, key_encipherment=False,
                          data_encipherment=False, key_agreement=False, key_cert_sign=True,
                          crl_sign=True, encipher_only=False, decipher_only=False),
            critical=True,
        )
        .sign(ca_key, hashes.SHA256())
    )  # fmt: skip
    key = ec.generate_private_key(ec.SECP256R1())
    cert = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, HOSTS[0])]))
        .issuer_name(ca_name).public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=7))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(h) for h in HOSTS]), False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), False
        )
        .sign(ca_key, hashes.SHA256())
    )  # fmt: skip
    pem = serialization.Encoding.PEM
    (folder / "authority.pem").write_bytes(ca.public_bytes(pem))
    (folder / "server.pem").write_bytes(cert.public_bytes(pem) + ca.public_bytes(pem))
    (folder / "server-key.pem").write_bytes(
        key.private_bytes(pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    )


@dataclass(frozen=True)
class Fixture:
    address: str
    exit_settings: tuple[str, ...]
    work_settings: tuple[str, ...]

    def restart_exit(self, *more: str) -> subprocess.CompletedProcess[str]:
        return run_dev("restart", "exit", *self.exit_settings, *more)

    def restart_work(self, *more: str) -> None:
        done = run_dev("restart", "work", *self.work_settings, *more)
        assert done.returncode == 0, done.stderr


@contextlib.contextmanager
def fixture_server() -> Iterator[Fixture]:
    """File 4, started as 18.3 writes it; leaving removes the server, its network, the settings."""
    # `./dev` runs under Git Bash on Windows, which would rewrite `K=/run/...` into a Windows path.
    os.environ.setdefault("MSYS2_ARG_CONV_EXCL", "*")
    env = read_env()
    container = exit_container(env)
    generated = find_generated_folder(ROOT) / "exit-fixture"
    generated.mkdir(exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="mc-fixture-"))
    _authority(folder)
    shutil.copyfile(folder / "authority.pem", generated / "authority.pem")
    docker("rm", "-f", FIXTURE_SERVER, check=False)
    if docker("network", "inspect", FIXTURE_NETWORK, check=False).returncode != 0:
        docker("network", "create", "--internal", FIXTURE_NETWORK)
    docker("run", "-d", "--name", FIXTURE_SERVER, "--network", FIXTURE_NETWORK, "--user", "0",
           "-v", f"{FIXTURES}:/fixtures:ro", "-v", f"{folder}:/certs:ro",
           "--entrypoint", "/app/.venv/bin/python", EXIT_IMAGE,
           "/fixtures/exit_fixture_server.py", "--cert", "/certs/server.pem",
           "--key", "/certs/server-key.pem")  # fmt: skip
    docker("network", "connect", FIXTURE_NETWORK, container, check=False)
    found = docker("inspect", "--format", "{{json .NetworkSettings.Networks}}", FIXTURE_SERVER)
    address = json.loads(found.stdout)[FIXTURE_NETWORK]["IPAddress"]
    pairs = ",".join(f"{h}={address}" for h in HOSTS)
    fixture = Fixture(
        address,
        ("--set", f"MC_EXIT_FIXTURE_HOSTS={pairs}",
         "--set", f"MC_EXIT_FIXTURE_AUTHORITY_FILE={EXIT_FIXTURE_AUTHORITY}"),
        ("--set", f"MC_EXIT_FIXTURE_AUTHORITY_FILE={generated / 'authority.pem'}"),
    )  # fmt: skip
    started = fixture.restart_exit()
    assert started.returncode == 0, started.stderr
    fixture.restart_work()
    try:
        yield fixture
    finally:
        docker("rm", "-f", FIXTURE_SERVER, check=False)
        docker("network", "disconnect", "--force", FIXTURE_NETWORK, container, check=False)
        docker("network", "rm", FIXTURE_NETWORK, check=False)
        run_dev("restart", "exit")
        run_dev("restart", "work")
        shutil.rmtree(folder, ignore_errors=True)


# --------------------------------------------------------------------------- items and manifests


def call(name: str, **args: object) -> dict:
    return {"tool_calls": [{"name": name, "args": args}], "usage": USAGE}


def scripted(ref: str, commands: list[str], hold: bool = False) -> dict:
    replies = [call("execute", command=c) for c in commands] + [
        call("write_file", file_path="/workspace/report.md", content="# AC report\n"),
        call("submit_output", output="report", value="/workspace/report.md", stated={}),
    ]
    return {"ref": ref, "body": {"kind": "scripted",
            "scripts": {"fetch": {"replies": replies, "when_exhausted": "stop"}}}}  # fmt: skip


def put_items(prefix: str, commands: list[str], recipe: dict, hooks: list | None = None) -> str:
    """The proof stage's items under one prefix; returns the agent profile's ref."""
    model = f"model:{prefix}@1"
    settings = {"model": model, "capabilities": []}
    if hooks:
        settings["hooks"] = hooks
    items = [
        scripted(model, commands),
        {"ref": f"harness_profile:{prefix}@1", "body": {"settings": {
            "provider": "provider:deep_agents@0.7.43", "sandbox_provider": "docker",
            "recipe": recipe}}},
        {"ref": f"agent_profile:{prefix}@1", "body": {"settings": settings}},
    ]  # fmt: skip
    with tempfile.TemporaryDirectory() as folder:
        for item in items:
            path = Path(folder) / (item["ref"].replace(":", "_").replace("@", "_") + ".yaml")
            path.write_text(f"ref: {json.dumps(item['ref'])}\nbody: {json.dumps(item['body'])}\n",
                            encoding="utf-8")  # fmt: skip
            command("put_item", path)
    return prefix


def manifest(prefix: str, grants: dict | None, network: str = "networked",
             provider: str | None = None) -> Path:  # fmt: skip
    sandbox: dict = {"network": network, "size": "small"}
    if provider:
        sandbox["provider"] = provider
    stage = {
        "key": "fetch", "kind": "agent", "instruction": "Fetch the three hosts and report.",
        "agent_profile": f"agent_profile:{prefix}@1",
        "harness_profile": f"harness_profile:{prefix}@1",
        "outputs": [{"name": "report", "form": "file", "media_type": "text/markdown",
                     "max_bytes": 65536}],
        "environment": {"sandbox": sandbox},
    }  # fmt: skip
    transfer = {"profile": "transfer_profile:standard@1"}
    workflow: dict = {"key": f"ac-sandbox-{prefix}", "transfer": transfer,
                      "inputs": [], "stages": [stage]}  # fmt: skip
    if grants is not None:
        workflow["environment"] = {"sandbox": {"grants": grants}}
    path = Path(tempfile.mkdtemp(prefix="mc-ac-")) / "ac.yaml"
    path.write_text(yaml.safe_dump({"manifest_version": 1, "workflow": workflow}), encoding="utf-8")
    return path


def keyed_grants(secret: str = "fixture_key") -> dict:
    return {"hosts": list(HOSTS),
            "secrets": [{"secret": f"secret:{secret}", "hosts": [HOSTS[0]]}]}  # fmt: skip


# ------------------------------------------------------------------------------------ reads


def send(path: Path) -> str:
    sent = run_dev("send", str(path))
    assert sent.returncode == 0, (sent.stdout, sent.stderr)
    return json.loads(sent.stdout)["run_id"]


def watch(run: str, seconds: int = 300) -> None:
    watched = run_dev("watch", run, "--timeout", str(seconds))
    assert watched.returncode == 0, (watched.stdout, watched.stderr)


def entries(run: str) -> list[dict]:
    return dev("record", run)["entries"]


def shells(run: str) -> list[dict]:
    return [e for e in entries(run) if e["kind"] == "shell"]


def output_of(run: str, entry: dict) -> str:
    """A `shell` entry's close body, `{"command", "output"}`, opened by its address."""
    parts, offset = [], 0
    while True:
        page = command("open", "--run-id", run, "--address", entry["address"],
                       "--offset", offset, "--limit", 32000)  # fmt: skip
        assert page["state"] == "present", page
        parts.append(page["text"] if page.get("text") is not None else "")
        if page["next"] is None:
            break
        offset = page["next"]
    text = "".join(parts)
    try:
        body = json.loads(text)
    except ValueError:
        return text
    return str(body.get("output", text)) if isinstance(body, dict) else text


def rows(run: str) -> tuple[list[dict], list[dict]]:
    """The run's sandbox rows and their exit events, read with the owner's scope."""
    with database(read_env()) as conn:
        sandboxes = conn.execute(
            "SELECT id, state, network, hosts FROM mission_control.sandbox WHERE run_id = %s",
            (run,)).fetchall()  # fmt: skip
        ids = [s[0] for s in sandboxes]
        events = conn.execute(
            "SELECT sandbox_id, host, outcome, secrets, fixture FROM mission_control.exit_event "
            "WHERE sandbox_id = ANY(%s) ORDER BY at", (ids,)).fetchall()  # fmt: skip
    keys = ("id", "state", "network", "hosts")
    fields = ("sandbox", "host", "outcome", "secrets", "fixture")
    return [dict(zip(keys, s, strict=True)) for s in sandboxes], [
        dict(zip(fields, e, strict=True)) for e in events
    ]


def engine_clean(sandbox: str) -> bool:
    left = docker("ps", "-a", "--filter", f"name={sandbox}", "--format", "{{.Names}}").stdout
    nets = docker("network", "ls", "--filter", f"name=mc-net-{sandbox}", "--format", "{{.Name}}")
    return not left.strip() and not nets.stdout.strip()


def nowhere(run: str) -> None:
    assert MARKER not in json.dumps(entries(run))
    plan = command("show_launch_plan", "--run-id", run)
    assert MARKER not in json.dumps(plan)


# -------------------------------------------------------------------------------- the walks


def ac_3(fixture: Fixture) -> str:
    """The proof of the step: one host keyed at the exit, one plain, one refused."""
    prefix = "ac3-" + uuid4().hex[:6]
    commands = [fetch(f"https://{HOSTS[0]}/"), fetch(f"https://{HOSTS[1]}/"),
                fetch("https://unlisted.example.test/"), "ls -R /skills /inputs"]  # fmt: skip
    put_items(prefix, commands, RECIPE)
    run = send(manifest(prefix, keyed_grants()))
    watch(run)
    found = shells(run)
    assert len(found) == 4, found
    outputs = [output_of(run, e) for e in found]
    assert KEYED_HASH in outputs[0], outputs[0]
    assert "none" in outputs[1], outputs[1]
    assert "host_not_granted" in outputs[2], outputs[2]
    assert all(e["state"] == "closed" for e in found)
    sandboxes, events = rows(run)
    (sandbox,) = sandboxes
    assert sandbox["state"] == "released" and sandbox["network"] == "networked"
    assert [(e["host"], e["outcome"], list(e["secrets"]), e["fixture"]) for e in events] == [
        (HOSTS[0], "keyed", ["fixture_key"], True),
        ("unlisted.example.test", "host_not_granted", [], False),
    ], events
    assert engine_clean(sandbox["id"])
    nowhere(run)
    return run


def prepared_images() -> dict[str, str]:
    listed = docker("images", "--no-trunc", "--format", "{{.Repository}}:{{.Tag}} {{.ID}}")
    return dict(line.split(" ", 1) for line in listed.stdout.splitlines()
                if line.startswith("mc-prepared:"))  # fmt: skip


def ac_5() -> None:
    """A prepared snapshot reused: the second run builds nothing; a changed recipe builds once.
    Read from the engine's images (its event buffer is too short on a shared engine)."""
    prefix = "ac5-" + uuid4().hex[:6]
    put_items(prefix, ["true"], RECIPE)
    path = manifest(prefix, None, network="locked")
    first = send(path)
    watch(first)
    after_first = prepared_images()
    second = send(path)
    watch(second)
    assert prepared_images() == after_first  # nothing built, nothing replaced
    changed = "ac5c-" + uuid4().hex[:6]
    put_items(changed, ["true"], changed_recipe())
    third = send(manifest(changed, None, network="locked"))
    watch(third, 900)
    after_third = prepared_images()
    assert len(set(after_third) - set(after_first)) == 1, (after_first, after_third)
    assert all(after_third[t] == i for t, i in after_first.items())


def ac_6(fixture: Fixture) -> None:
    """A worker lost during a command: one `shell` entry, closed `abandoned`, and no second."""
    prefix = "ac6-" + uuid4().hex[:6]
    put_items(prefix, ["sleep 30", "true"], RECIPE)
    run = send(manifest(prefix, None, network="locked"))
    deadline = time.time() + 300
    while time.time() < deadline:
        if any(e["state"] == "open" for e in shells(run)):
            break
        time.sleep(2)
    fixture.restart_work()
    run_dev("watch", run, "--timeout", "600")
    found = shells(run)
    # The first command, `sleep 30`, was open when the worker went: closed `abandoned`, once.
    assert found and found[0]["state"] == "abandoned", found
    assert sum(e["state"] == "abandoned" for e in found) == 1, found
    sandboxes, _ = rows(run)
    assert all(s["state"] == "released" for s in sandboxes)
    assert all(engine_clean(s["id"]) for s in sandboxes)


def ac_7(fixture: Fixture) -> None:
    """An archived key at the exit, then the two production starts refused."""
    env = read_env()
    put = subprocess.run(
        [console_script("missionctl"), "put_secret", "--name", "ac_seven", "--hosts", HOSTS[0],
         "--json"], cwd=ROOT, input=f"{MARKER}\n", capture_output=True, text=True,
        encoding="utf-8", check=False, timeout=120,
    )  # fmt: skip
    assert put.returncode == 0, put.stderr
    started = fixture.restart_exit("--set", "MC_EXIT_CACHE_SECONDS=1")
    assert started.returncode == 0, started.stderr
    prefix = "ac7-" + uuid4().hex[:6]
    put_items(prefix, [fetch(f"https://{HOSTS[0]}/"), "sleep 20", fetch(f"https://{HOSTS[0]}/")],
              RECIPE)  # fmt: skip
    run = send(manifest(prefix, keyed_grants("ac_seven")))
    deadline = time.time() + 300
    while time.time() < deadline and len(shells(run)) < 2:
        time.sleep(1)
    assert command("archive_secret", "--name", "ac_seven")["state"] == "archived"
    watch(run)
    outputs = [output_of(run, e) for e in shells(run)]
    assert KEYED_HASH in outputs[0] and "none" in outputs[2], outputs
    reply = check(manifest(prefix, keyed_grants("ac_seven")).read_bytes())
    found = {(r["code"], r["reason"]) for r in reply["refusals"]}
    assert ("SECRET_NOT_GRANTABLE", "archived") in found, reply
    container = exit_container(env)
    for extra, word in (
        (("--set", "MC_PRODUCTION=true", "--set", "MC_OWN_HOSTS=mission-control.example"),
         "MC_EXIT_FIXTURE"),
        (("--set", "MC_PRODUCTION=true"), "MC_OWN_HOSTS"),
    ):  # fmt: skip
        settings = fixture.exit_settings if word == "MC_EXIT_FIXTURE" else ()
        refused = run_dev("restart", "exit", *settings, *extra)
        assert refused.returncode != 0
        last = docker("logs", "--tail", "1", container, check=False)
        assert word in (last.stdout + last.stderr), (last.stdout, last.stderr)
    assert fixture.restart_exit().returncode == 0


def ac_11_b() -> str:
    """AC-4's stage on `langsmith`: refused by name while its network cells are `documented`."""
    table = ROOT / "src/mission_control/domain/sandbox/table_data/sandbox_providers/langsmith.yaml"
    cells = yaml.safe_load(table.read_text(encoding="utf-8"))["cells"]
    states = {cells[c]["proof_state"] for c in ("locked_network", "network_allow_list")}
    prefix = "ac11-" + uuid4().hex[:6]
    put_items(prefix, ["true"], RECIPE)
    path = manifest(prefix, None, network="locked", provider="langsmith")
    if states != {"qualified"}:
        reply = check(path.read_bytes())
        codes = {(r["code"], r["reason"]) for r in reply["refusals"]}
        assert ("SANDBOX_ABILITY_NOT_QUALIFIED", "locked_network") in codes, reply
        return "not_built"
    run = send(path)
    watch(run)
    return "passed"


def _second_tenant(env: dict[str, str]) -> tuple[object, str]:
    """Tenant B with its owner and a credential, made as 07's AC-8 makes one."""
    import asyncio
    from datetime import UTC, datetime, timedelta

    from tests.acceptance.test_01_architecture import mint_credential, read_issuer_key
    from tools.dev.runs import Client

    from mission_control.adapters.local.missionctl_profile import MissionctlProfile
    from mission_control.adapters.mcp.mcp_server_client import McpServerClient
    from mission_control.adapters.postgres.postgres_catalog import PostgresCatalog
    from mission_control.adapters.postgres.scope import AsyncpgLoginPool
    from mission_control.adapters.postgres.wrappers import functions
    from mission_control.application.catalog.catalog import SHIPPED_SEED_DIR, Catalog
    from mission_control.bootstrap.process_settings import read_settings
    from mission_control.domain.surface.edge_types import PrincipalId, TenantId

    subject = "sandbox-ac-9-" + uuid4().hex[:8]
    issuer = read_settings("api", env).issuer
    application = yaml.safe_load(Path(env["MC_INSTALLATION_FILE"]).read_bytes())["tenant"][
        "application"
    ]
    tenant = uuid4()
    owner = PrincipalId(uuid4())

    async def create() -> None:
        installer = AsyncpgLoginPool(
            "mc_installation", env["MC_DATABASE_URL_ADMIN"], role="mc_installation"
        )
        try:
            await functions.create_tenant(installer, tenant, application, subject)
            await functions.put_principal(installer, owner, tenant, "person", issuer, subject, None)
        finally:
            await installer.close()
        # Tenant B's catalog holds the shipped items, as the API loads them for the first tenant.
        api = AsyncpgLoginPool("mc_api", env["MC_DATABASE_URL_API"])
        try:
            catalog = Catalog(PostgresCatalog(api), McpServerClient(False), False, owner)
            await catalog.load_shipped(TenantId(tenant), [SHIPPED_SEED_DIR])
        finally:
            await api.close()

    asyncio.run(create())
    token = mint_credential(read_issuer_key(Path(env["MC_ISSUER_KEY_FILE"])), issuer, subject,
                            datetime.now(UTC), timedelta(hours=1))  # fmt: skip
    return Client(MissionctlProfile(env["MC_API_URL"], token, "owner")), str(tenant)


def ac_9(fixture: Fixture) -> None:
    """Two tenants at once: each sandbox on a network of its own, no reach between them, and
    each tenant's rows its own (R-10-68, R-10-74; SD-105; SD-176)."""
    import threading

    from tools.dev.runs import send as client_send

    env = read_env()
    other, other_tenant = _second_tenant(env)
    hold = "sleep 40"
    prefix = "ac9-" + uuid4().hex[:6]
    put_items(prefix, [hold, fetch(f"https://{HOSTS[0]}/")], RECIPE)
    for item in _items_yaml(prefix, [hold, fetch(f"https://{HOSTS[1]}/")], RECIPE):
        parts = {"document": ("item.yaml", item), "request": (None, "{}", "application/json")}
        put = other.http.post("/v1/acts/put_item", files=parts,
                              headers={"MC-Request-Id": uuid4().hex})  # fmt: skip
        assert put.status_code == 200, put.text
    mine = manifest(prefix, keyed_grants())
    theirs = manifest(prefix, {"hosts": [HOSTS[1]]})
    runs: dict[str, str] = {}
    sent = threading.Thread(
        target=lambda: runs.update(b=client_send(other, theirs, {}, True)["run_id"])
    )
    sent.start()
    runs["a"] = send(mine)
    sent.join()
    deadline = time.time() + 300
    a_rows: list[dict] = []
    b_rows: list[tuple] = []
    while time.time() < deadline:
        a_rows, _ = rows(runs["a"])
        with database(env) as conn:
            conn.execute("SELECT set_config('mc.tenant_id', %s, true)", (other_tenant,))
            b_rows = conn.execute(
                "SELECT id, host(exit_address) FROM mission_control.sandbox "
                "WHERE run_id = %s AND state = 'running'", (runs["b"],)).fetchall()  # fmt: skip
        if a_rows and a_rows[0]["state"] == "running" and b_rows:
            break
        time.sleep(2)
    (a_sandbox,), ((b_sandbox, b_address),) = a_rows, b_rows
    nets = docker("inspect", "--format", "{{json .NetworkSettings.Networks}}", a_sandbox["id"])
    assert list(json.loads(nets.stdout)) == [f"mc-net-{a_sandbox['id']}"]
    probe = docker("exec", a_sandbox["id"], "python3", "-c",
                   f"import socket;socket.create_connection(('{b_address}',8080),timeout=5)",
                   check=False)  # fmt: skip
    assert probe.returncode != 0, probe.stdout
    watch(runs["a"])
    watch_other = time.time() + 300
    while time.time() < watch_other:
        if other.call("show_run", {"run_id": runs["b"]}).get("status") == "ended":
            break
        time.sleep(3)
    _, a_events = rows(runs["a"])
    assert all(e["sandbox"] == a_sandbox["id"] for e in a_events)
    with database(env) as conn:
        seen = "SELECT 1 FROM mission_control.sandbox WHERE id = %s"
        assert not conn.execute(seen, (b_sandbox,)).fetchall()
    assert command("list_secrets")["secrets"] and not other.call("list_secrets", {})["secrets"]


def _items_yaml(prefix: str, commands: list[str], recipe: dict) -> list[bytes]:
    model = f"model:{prefix}@1"
    items = [
        scripted(model, commands),
        {"ref": f"harness_profile:{prefix}@1", "body": {"settings": {
            "provider": "provider:deep_agents@0.7.43", "sandbox_provider": "docker",
            "recipe": recipe}}},
        {"ref": f"agent_profile:{prefix}@1",
         "body": {"settings": {"model": model, "capabilities": []}}},
    ]  # fmt: skip
    return [f"ref: {json.dumps(i['ref'])}\nbody: {json.dumps(i['body'])}\n".encode() for i in items]
