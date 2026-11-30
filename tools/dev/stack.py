"""The local stack: `./dev up`, `./dev down`, `./dev restart` (02, 7.4; 07, 7.7 and 9.10).

    ./dev up [--fresh]               the stack from deployments/local/compose.yaml, then the install
    ./dev down                       stop the processes and the services; the volumes stay
    ./dev restart P [--set K=V]...   one process again, from local.env with the settings given
    ./dev stack versions             the stack's versions as JSON, for ./dev accept (2: not up)

A first run writes the five generated files of `deployments/local/.generated/` together, before
the services start: `local.env`, `installation.yaml` (the seed file), `postgres.env`,
`object-storage.env` and `object-storage-key.json`. Later runs read them; a run that finds some and
not all exits 1 and names the missing one. `--fresh` stops the processes, removes the three volumes
and the five files, and is a first run. The stack belongs to the working tree that has `main`
checked out: in a Git worktree `./dev up` starts nothing and reads that tree's files. A session
takes the stack with the claim file `<DEV_LEDGER_DIR>/stack-claim.md`.

Ports: 7.4's are the defaults (55432, 7233, 8333). A first run that finds one taken takes the next
free one and writes it into `local.env`, which compose reads (John's ruling, 2026-11-29).
Runs in the repository's environment (`uv run`): it needs psycopg, temporalio, botocore and the
contract package. Exit codes: 0 done, 1 failed (the line names what), 2 usage, 3 not ready.
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import os
import secrets
import shutil
import signal
import socket
import string
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[2]
PROJECT = "mission-control-local"
VOLUMES = ("postgres-data", "temporal-data", "object-storage-data")
FILES = (
    "local.env",
    "installation.yaml",
    "postgres.env",
    "object-storage.env",
    "object-storage-key.json",
)
LOGINS = (
    "mc_api",
    "mc_decider",
    "mc_unit",
    "mc_dispatcher",
    "mc_views",
    "mc_drainer",
    "mc_ingress",
)
INSTALLATION = "belllabs-local"
NAMESPACE = "mission-control"
SEARCH_ATTRIBUTES = ("McRun", "McAddress", "McKind")
ADMIN_TOOLS = "temporalio/admin-tools:1.31.0"
WAIT_SECONDS = 60.0
DEFAULT_PORTS = {
    "MC_LOCAL_POSTGRES_PORT": 55432,
    "MC_LOCAL_TEMPORAL_PORT": 7233,
    "MC_LOCAL_OBJECT_STORAGE_PORT": 8333,
    "api": 8700,
    "ingress": 8701,
    "scheduler": 8702,
    "work": 8703,
}
# The four processes of 01's 7.8: entry point and health address. They are MCB-3's.
PROCESSES = {
    "api": ("mission_control.bootstrap.api_process", "MC_API_BIND"),
    "scheduler": ("mission_control.bootstrap.scheduler_process", "MC_SCHEDULER_HEALTH_BIND"),
    "work": ("mission_control.bootstrap.work_process", "MC_WORK_HEALTH_BIND"),
    "ingress": ("mission_control.bootstrap.ingress_process", "MC_INGRESS_BIND"),
}


class StackError(Exception):
    """`./dev` prints `dev: <it>` and exits 1."""


def say(message: str) -> None:
    print(f"dev: {message}", file=sys.stderr, flush=True)


# ------------------------------------------------------------------------------ the trees


def main_tree() -> Path:
    """The working tree that has `main` checked out: the stack and its files are that tree's."""
    done = subprocess.run(
        ["git", "-C", str(ROOT), "worktree", "list", "--porcelain"],
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    path: Path | None = None
    for line in done.stdout.splitlines():
        if line.startswith("worktree "):
            path = Path(line.removeprefix("worktree "))
        elif line == "branch refs/heads/main" and path is not None:
            return path.resolve()
    return ROOT


def generated_dir() -> Path:
    return main_tree() / "deployments" / "local" / ".generated"


def compose_file() -> Path:
    return main_tree() / "deployments" / "local" / "compose.yaml"


def ledger_dir() -> Path | None:
    named = os.environ.get("DEV_LEDGER_DIR")
    if named:
        return Path(named)
    for parent in ROOT.parents:
        if (parent / ".ledger").is_dir():
            return parent / ".ledger"
    return None


# --------------------------------------------------------------------------- the files


def read_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip()
    return values


def write_private(path: Path, text: str) -> None:
    """Write under a temporary name, then rename, so a file that exists is whole; 0600 on POSIX."""
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(text, encoding="utf-8", newline="\n")
    if os.name == "posix":
        temporary.chmod(0o600)
    temporary.replace(path)


def random_text(length: int, alphabet: str) -> str:
    return "".join(secrets.choice(alphabet) for _ in range(length))


def port_is_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def choose_port(default: int, taken: set[int]) -> int:
    for port in range(default, default + 200):
        if port not in taken and port_is_free(port):
            taken.add(port)
            return port
    raise StackError(f"no free port from {default} to {default + 199}")


def write_generated_files(folder: Path) -> None:
    """The five files of a first run, written before the services start (02, 7.4; 07, 7.7)."""
    folder.mkdir(parents=True, exist_ok=True)
    taken: set[int] = set()
    ports = {name: choose_port(default, taken) for name, default in DEFAULT_PORTS.items()}
    for name, default in DEFAULT_PORTS.items():
        if ports[name] != default:
            say(f"port {default} ({name}) is taken; using {ports[name]}")
    alphabet = string.ascii_letters + string.digits
    passwords = {login: random_text(32, alphabet) for login in (*LOGINS, "mc_admin")}
    pg = ports["MC_LOCAL_POSTGRES_PORT"]

    def url(login: str) -> str:
        secret = quote(passwords[login], safe="")
        return f"postgresql://{login}:{secret}@127.0.0.1:{pg}/mission_control"

    bucket = f"mc-{INSTALLATION}-custody"
    key_id = random_text(20, string.ascii_uppercase + string.digits)
    secret = random_text(40, alphabet)
    key_file = folder / "object-storage-key.json"
    settings = {
        "MC_INSTALLATION": INSTALLATION,
        **{f"MC_DATABASE_URL_{login.removeprefix('mc_').upper()}": url(login) for login in LOGINS},
        "MC_DATABASE_URL_ADMIN": url("mc_admin"),
        "MC_TEMPORAL_ADDRESS": f"127.0.0.1:{ports['MC_LOCAL_TEMPORAL_PORT']}",
        "MC_TEMPORAL_NAMESPACE": NAMESPACE,
        "MC_API_BIND": f"127.0.0.1:{ports['api']}",
        "MC_INGRESS_BIND": f"127.0.0.1:{ports['ingress']}",
        "MC_SCHEDULER_HEALTH_BIND": f"127.0.0.1:{ports['scheduler']}",
        "MC_WORK_HEALTH_BIND": f"127.0.0.1:{ports['work']}",
        "MC_API_URL": f"http://127.0.0.1:{ports['api']}",
        "MC_AGENT_SLOTS": "4",
        "MC_ISSUER": f"mc:{INSTALLATION}",
        "MC_ISSUER_JWKS": str(folder / "issuer-jwks.json"),
        "MC_ISSUER_KEY_FILE": str(folder / "issuer-key.pem"),
        "MC_INSTALLATION_FILE": str(folder / "installation.yaml"),
        "MC_PRODUCTION": "false",
        "MC_OBJECT_STORAGE_URL": f"http://127.0.0.1:{ports['MC_LOCAL_OBJECT_STORAGE_PORT']}",
        "MC_OBJECT_STORAGE_REGION": "us-east-1",
        "MC_OBJECT_STORAGE_BUCKET": bucket,
        "MC_OBJECT_STORAGE_ACCESS_KEY_FILE": str(key_file),
        # Read by compose only, for the published ports.
        **{name: str(ports[name]) for name in DEFAULT_PORTS if name.startswith("MC_LOCAL_")},
    }
    local_env = "# Written by the first ./dev up (02, 7.4). Never committed.\n" + "".join(
        f"{key}={value}\n" for key, value in settings.items()
    )
    seed = (
        f"installation: {INSTALLATION}\n"
        "tenant:\n"
        f"  id: {uuid.uuid4()}\n"
        "  application: ai-engineer\n"
        "  slug: john\n"
        "owner:\n"
        f"  principal: {uuid.uuid4()}\n"
        "  subject: john\n"
    )
    write_private(
        key_file, json.dumps({"access_key_id": key_id, "secret_access_key": secret}) + "\n"
    )
    write_private(
        folder / "object-storage.env",
        f"AWS_ACCESS_KEY_ID={key_id}\nAWS_SECRET_ACCESS_KEY={secret}\nS3_BUCKET={bucket}\n",
    )
    write_private(folder / "postgres.env", f"POSTGRES_PASSWORD={random_text(32, alphabet)}\n")
    write_private(folder / "installation.yaml", seed)
    write_private(folder / "local.env", local_env)


def read_generated_files(folder: Path) -> bool:
    """True on a first run (none of the five); raises when some are there and not all."""
    present = [name for name in FILES if (folder / name).is_file()]
    if not present:
        return True
    missing = [name for name in FILES if name not in present]
    if missing:
        raise StackError(
            f"deployments/local/.generated/{missing[0]} is missing while other generated files"
            " exist;"
            " ./dev up --fresh writes them anew"
        )
    return False


# ------------------------------------------------------------------------------ compose


def compose(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    command = [
        "docker", "compose", "--project-name", PROJECT, "-f", str(compose_file()),
        "--env-file", str(generated_dir() / "local.env"), *args,
    ]  # fmt: skip
    done = subprocess.run(command, capture_output=True, text=True, check=False)
    if check and done.returncode != 0:
        raise StackError(f"docker compose {' '.join(args)} failed: {done.stderr.strip()}")
    return done


def compose_down_with_volumes() -> None:
    """Remove the stack's containers and its three volumes, and nothing of any other project."""
    if (generated_dir() / "local.env").is_file():
        compose("down", "--volumes", "--remove-orphans")
    else:
        subprocess.run(
            ["docker", "compose", "--project-name", PROJECT, "-f", str(compose_file()), "down",
             "--volumes", "--remove-orphans"],
            capture_output=True, text=True, check=False,
            env={**os.environ, "MC_LOCAL_POSTGRES_PORT": "1", "MC_LOCAL_TEMPORAL_PORT": "1",
                 "MC_LOCAL_OBJECT_STORAGE_PORT": "1"},
        )  # fmt: skip
        # With no env_file there is no project to read: remove its volumes by their names.
        for volume in VOLUMES:
            subprocess.run(["docker", "volume", "rm", "-f", f"{PROJECT}_{volume}"],
                           capture_output=True, check=False)  # fmt: skip


def wait_for(service: str, attempt: Callable[[], bool], seconds: float = WAIT_SECONDS) -> None:
    """Try once a second; after `seconds` without success, fail naming the service."""
    deadline = time.monotonic() + seconds
    while True:
        try:
            if attempt():
                return
        except Exception:
            pass
        if time.monotonic() > deadline:
            raise StackError(f"the service {service} did not answer within {int(seconds)} seconds")
        time.sleep(1)


def service_healthy(service: str) -> bool:
    done = compose("ps", "--format", "json", service, check=False)
    for line in done.stdout.splitlines():
        if line.strip() and json.loads(line).get("Health") == "healthy":
            return True
    return False


def apply_temporal_schema() -> None:
    """Temporal's schema on temporal-store, in the admin-tools image (02's BUILD-QUESTIONS, 14)."""
    script = compose_file().parent / "temporal" / "setup-schema.sh"
    done = subprocess.run(
        ["docker", "run", "--rm", "--network", f"{PROJECT}_default",
         "-e", "POSTGRES_SEEDS=temporal-store", "-e", "POSTGRES_USER=temporal",
         "-e", "SQL_PASSWORD=temporal", "-e", "DB_PORT=5432",
         "-v", f"{script}:/setup-schema.sh:ro", "--entrypoint", "sh",
         ADMIN_TOOLS, "/setup-schema.sh"],
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    if done.returncode != 0:
        raise StackError(
            f"Temporal's schema on temporal-store failed: {done.stderr.strip()[-800:]}"
        )


# ----------------------------------------------------------------------- the services


def superuser_url(env: dict[str, str]) -> str:
    password = read_env(generated_dir() / "postgres.env")["POSTGRES_PASSWORD"]
    port = env["MC_LOCAL_POSTGRES_PORT"]
    return f"postgresql://postgres:{quote(password, safe='')}@127.0.0.1:{port}/postgres"


def postgres_answers(env: dict[str, str]) -> bool:
    import psycopg

    with psycopg.connect(superuser_url(env), connect_timeout=3) as connection:
        connection.execute("SELECT 1")
    return True


def make_admin(env: dict[str, str]) -> None:
    """The role mc_admin (CREATEROLE, no SUPERUSER) and the database it owns (01, section 8)."""
    import psycopg
    from psycopg import sql

    admin_password = env["MC_DATABASE_URL_ADMIN"].split("://mc_admin:", 1)[1].split("@", 1)[0]
    from urllib.parse import unquote

    with psycopg.connect(superuser_url(env), autocommit=True) as connection:
        if (
            connection.execute("SELECT 1 FROM pg_roles WHERE rolname = 'mc_admin'").fetchone()
            is None
        ):
            create = sql.SQL("CREATE ROLE mc_admin LOGIN CREATEROLE NOSUPERUSER PASSWORD {}")
            connection.execute(create.format(sql.Literal(unquote(admin_password))))
        if (
            connection.execute(
                "SELECT 1 FROM pg_database WHERE datname = 'mission_control'"
            ).fetchone()
            is None
        ):
            connection.execute("CREATE DATABASE mission_control OWNER mc_admin")


async def _temporal_ready(address: str, namespace: str) -> None:
    from datetime import timedelta

    from google.protobuf.duration_pb2 import Duration
    from temporalio.api.enums.v1 import IndexedValueType
    from temporalio.api.operatorservice.v1 import (
        AddSearchAttributesRequest,
        ListSearchAttributesRequest,
    )
    from temporalio.api.workflowservice.v1 import DescribeNamespaceRequest, RegisterNamespaceRequest
    from temporalio.client import Client
    from temporalio.service import RPCError

    client = await Client.connect(address, namespace=namespace)
    try:
        await client.workflow_service.describe_namespace(
            DescribeNamespaceRequest(namespace=namespace)
        )
    except RPCError:
        retention = Duration()
        retention.FromTimedelta(timedelta(days=3))
        await client.workflow_service.register_namespace(
            RegisterNamespaceRequest(
                namespace=namespace, workflow_execution_retention_period=retention
            )
        )
        await client.workflow_service.describe_namespace(
            DescribeNamespaceRequest(namespace=namespace)
        )
    listed = await client.operator_service.list_search_attributes(
        ListSearchAttributesRequest(namespace=namespace)
    )
    keyword = IndexedValueType.INDEXED_VALUE_TYPE_KEYWORD
    missing = {}
    for name in SEARCH_ATTRIBUTES:
        held = listed.custom_attributes.get(name)
        if held is None:
            missing[name] = keyword
        elif held != keyword:
            raise StackError(f"the Temporal search attribute {name} exists with another type")
    if missing:
        await client.operator_service.add_search_attributes(
            AddSearchAttributesRequest(namespace=namespace, search_attributes=missing)
        )


def temporal_ready(env: dict[str, str]) -> None:
    """The namespace answers, made when absent, with the three keyword search attributes (05)."""
    address, namespace = env["MC_TEMPORAL_ADDRESS"], env["MC_TEMPORAL_NAMESPACE"]
    errors: list[str] = []

    def attempt() -> bool:
        try:
            asyncio.run(_temporal_ready(address, namespace))
            return True
        except StackError:
            raise
        except Exception as error:
            errors[:] = [str(error)]
            return False

    try:
        wait_for("temporal", attempt)
    except StackError as error:
        raise StackError(f"{error}: {errors[0] if errors else ''}".rstrip(": ")) from error


def head_bucket(env: dict[str, str]) -> bool:
    """A signed HeadBucket of the custody bucket, with the client settings of 07's 7.7."""
    import botocore.session
    from botocore.config import Config

    key = json.loads(Path(env["MC_OBJECT_STORAGE_ACCESS_KEY_FILE"]).read_text(encoding="utf-8"))
    client = botocore.session.get_session().create_client(
        "s3",
        endpoint_url=env["MC_OBJECT_STORAGE_URL"],
        region_name=env["MC_OBJECT_STORAGE_REGION"],
        aws_access_key_id=key["access_key_id"],
        aws_secret_access_key=key["secret_access_key"],
        config=Config(
            signature_version="s3v4",
            s3={"addressing_style": "path"},
            request_checksum_calculation="when_required",
            response_checksum_validation="when_required",
            connect_timeout=2,
            read_timeout=2,
            retries={"max_attempts": 1},
        ),
    )
    client.head_bucket(Bucket=env["MC_OBJECT_STORAGE_BUCKET"])
    return True


def newest_version() -> str:
    from mission_control_db_contract.install import versions_folder

    found = (
        sorted(
            (tuple(int(p) for p in d.name.split(".")), d.name)
            for d in versions_folder().iterdir()
            if d.is_dir() and (d / "schema.sql").is_file()
        )
        if versions_folder().is_dir()
        else []
    )
    if not found:
        raise StackError("the contract package holds no schema version: ./dev cut schema 1.0.0")
    return found[-1][1]


def install_schema(env: dict[str, str]) -> str:
    """The contract package's install, each login's password from local.env (02, 8, the install).

    Until MCB-3's installer exists, ./dev up makes this call itself; then the installer makes it."""
    from urllib.parse import unquote, urlsplit

    import psycopg

    from mission_control_db_contract import install, installer_lock

    logins = {
        login: unquote(
            urlsplit(env[f"MC_DATABASE_URL_{login.removeprefix('mc_').upper()}"]).password or ""
        )
        for login in LOGINS
    }
    version = newest_version()
    with psycopg.connect(env["MC_DATABASE_URL_ADMIN"], autocommit=True) as connection:
        with installer_lock(connection):
            outcome = install(connection, logins, version)
    say(f"schema version {version}: {outcome}")
    return version


# ----------------------------------------------------------------------- the processes


def run_folder() -> Path:
    return generated_dir() / "run"


def process_built(process: str) -> bool:
    module = PROCESSES[process][0]
    return (main_tree() / "src" / Path(*module.split("."))).with_suffix(".py").is_file()


def stop_process(process: str) -> None:
    pid_file = run_folder() / f"{process}.pid"
    if not pid_file.is_file():
        return
    pid = int(pid_file.read_text(encoding="utf-8").strip() or "0")
    if pid:
        try:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, check=False
                )
            else:
                os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    pid_file.unlink(missing_ok=True)


def health_answers(bind: str) -> bool:
    try:
        with urllib.request.urlopen(f"http://{bind}/healthz", timeout=2) as reply:
            return bool(reply.status == 200)
    except (urllib.error.URLError, OSError):
        return False


def start_process(process: str, env: dict[str, str], overrides: dict[str, str]) -> None:
    module, bind_setting = PROCESSES[process]
    if not process_built(process):
        raise StackError(f"the process {process} ({module}) is not built yet: it is MCB-3's")
    run_folder().mkdir(parents=True, exist_ok=True)
    environment = {**os.environ, **env, **overrides}
    log = (run_folder() / f"{process}.log").open("ab")
    new_group = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    flags = new_group if os.name == "nt" else 0
    child = subprocess.Popen(
        [sys.executable, "-X", "utf8", "-m", module], cwd=main_tree(), env=environment,
        stdout=log, stderr=subprocess.STDOUT, creationflags=flags,
    )  # fmt: skip
    (run_folder() / f"{process}.pid").write_text(str(child.pid), encoding="utf-8")
    bind = environment[bind_setting]
    wait_for(process, lambda: health_answers(bind))


# --------------------------------------------------------------------------- the claim


def take_claim() -> None:
    folder = ledger_dir()
    if folder is None:
        return
    claim = folder / "stack-claim.md"
    tree = str(main_tree())
    if claim.is_file():
        text = claim.read_text(encoding="utf-8")
        if f"Working tree: {tree}" not in text:
            raise StackError(
                f"the local stack is claimed: {claim}; wait for its walk, or remove the claim"
            )
    claim.write_text(
        "# The local stack is taken (02, 7.4; 15.2)\n\n"
        f"Working tree: {tree}\n"
        f"Agent: {os.environ.get('DEV_AGENT', 'unknown')}\n"
        f"Taken: {dt.datetime.now(dt.UTC).strftime('%Y-%m-%dT%H:%M:%SZ')}\n",
        encoding="utf-8", newline="\n",
    )  # fmt: skip


def give_back_claim() -> None:
    folder = ledger_dir()
    if folder is None:
        return
    claim = folder / "stack-claim.md"
    if claim.is_file() and f"Working tree: {main_tree()}" in claim.read_text(encoding="utf-8"):
        claim.unlink()


# ------------------------------------------------------------------------------ verbs


def up(fresh: bool) -> int:
    if main_tree() != ROOT:
        say(f"this is a worktree: the stack is the tree {main_tree()}'s; nothing started here")
        return 0 if (generated_dir() / "local.env").is_file() else 1
    if shutil.which("docker") is None:
        say("docker is not on PATH: start Docker Desktop")
        return 3
    take_claim()
    folder = generated_dir()
    if fresh:
        for process in PROCESSES:
            stop_process(process)
        compose_down_with_volumes()
        for name in FILES:
            (folder / name).unlink(missing_ok=True)
        shutil.rmtree(run_folder(), ignore_errors=True)
        for name in ("issuer-jwks.json", "issuer-key.pem"):
            (folder / name).unlink(missing_ok=True)
    first = read_generated_files(folder)
    if first:
        write_generated_files(folder)
        say("a first run: wrote the five files of deployments/local/.generated/")
    env = read_env(folder / "local.env")
    compose("up", "--detach", "--wait", "postgres", "temporal-store", "object-storage")
    wait_for("postgres", lambda: postgres_answers(env))
    apply_temporal_schema()
    compose("up", "--detach", "temporal")
    temporal_ready(env)
    make_admin(env)
    wait_for("object-storage", lambda: head_bucket(env))
    version = install_schema(env)
    started = []
    for process in PROCESSES:
        if process_built(process):
            stop_process(process)
            start_process(process, env, {})
            started.append(process)
    if not started:
        say("the four processes are MCB-3's and are not built yet: none started")
    print(json.dumps({"stack": "up", "fresh": fresh, "first_run": first, "schema_version": version,
                      "processes": started}, indent=2))  # fmt: skip
    return 0


def down() -> int:
    if main_tree() != ROOT:
        say(f"this is a worktree: the stack is the tree {main_tree()}'s; stop it there")
        return 1
    for process in PROCESSES:
        stop_process(process)
    if (generated_dir() / "local.env").is_file():
        compose("down")
    give_back_claim()
    say("the local stack is down; its volumes stay (./dev up --fresh removes them)")
    return 0


def restart(process: str, settings: list[str]) -> int:
    overrides = {}
    for item in settings:
        if "=" not in item:
            say(f"--set takes KEY=VALUE, not {item}")
            return 2
        key, value = item.split("=", 1)
        overrides[key] = value
    local_env = generated_dir() / "local.env"
    if not local_env.is_file():
        raise StackError("the local stack is not up: ./dev up")
    stop_process(process)
    start_process(process, read_env(local_env), overrides)
    say(f"{process} is up and its health check answers 200")
    return 0


async def _temporal_version(address: str) -> str:
    from temporalio.api.workflowservice.v1 import GetSystemInfoRequest
    from temporalio.client import Client

    client = await Client.connect(address)
    info = await client.workflow_service.get_system_info(GetSystemInfoRequest())
    return str(info.server_version)


def versions() -> int:
    """The stack's versions, for `./dev accept`. Exit 2 when the stack is not up."""
    import psycopg

    local_env = generated_dir() / "local.env"
    if not local_env.is_file():
        say("the local stack is not up: ./dev up")
        return 2
    env = read_env(local_env)
    try:
        with psycopg.connect(
            env["MC_DATABASE_URL_ADMIN"], connect_timeout=3, autocommit=True
        ) as connection:
            postgresql = connection.execute("SHOW server_version").fetchone()
            connection.execute("SET ROLE mc_installation")
            contract = connection.execute("SELECT mission_control.contract_version()").fetchone()
        temporal = asyncio.run(asyncio.wait_for(_temporal_version(env["MC_TEMPORAL_ADDRESS"]), 5))
        head_bucket(env)
    except Exception as error:
        say(f"the local stack is not up: {error}".strip())
        return 2
    print(json.dumps({
        "postgresql": postgresql[0] if postgresql else None,
        "temporal_server": temporal,
        "contract": contract[0] if contract else None,
    }))  # fmt: skip
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="./dev", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="verb", required=True)
    p_up = sub.add_parser("up", help="start the local stack and install the schema")
    p_up.add_argument("--fresh", action="store_true", help="remove the volumes and the files first")
    sub.add_parser("down", help="stop the local stack; the volumes stay")
    p_restart = sub.add_parser("restart", help="start one process again")
    p_restart.add_argument("process", choices=sorted(PROCESSES))
    p_restart.add_argument("--set", action="append", default=[], metavar="KEY=VALUE")
    sub.add_parser("versions", help="the stack's versions as JSON")
    args = parser.parse_args(argv)
    try:
        if args.verb == "up":
            return up(args.fresh)
        if args.verb == "down":
            return down()
        if args.verb == "restart":
            return restart(args.process, args.set)
        return versions()
    except StackError as error:
        say(str(error))
        return 1


if __name__ == "__main__":
    sys.exit(main())
