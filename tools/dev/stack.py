"""The local stack: `./dev up`, `./dev down`, `./dev restart` (02, 7.4; 07, 7.7 and 9.10).

    ./dev up [--fresh] [--seed DIR] [--database stack|PLANE [--yes-remote]]
                                     the stack from deployments/local/compose.yaml, the installer,
                                     then the four processes; `--seed` starts api and work on a
                                     seed folder (MC_SEED_DIR), such as a fixture's scripted model
    ./dev down                       stop the processes and the services; the volumes stay
    ./dev restart P [--set K=V]...   one process again, from local.env with the settings given
    ./dev agent NAME                 an agent's credential and its missionctl profile (MCP, API)

`./dev accept` also runs three entries of `stack.py` that are no command of `./dev`: `claim`, which
takes the claim for a walk (it prints `{"taken": true, "text": ...}` with the claim's whole text
when it took it, `{"taken": false, "text": null}` when this session held it already),
`give-back [--text T]`, which removes this session's claim, and given `--text` only a claim of that
whole text, and `versions`, which prints the stack's versions as JSON, or exits 2 when the stack
does not answer or another session holds it.

A first run writes the five generated files of `deployments/local/.generated/` together, before
the services start: `local.env`, `installation.yaml` (the seed file), `postgres.env`,
`object-storage.env` and `object-storage-key.json`. Later runs read them; a run that finds some and
not all exits 1 and names the missing one. `--fresh` stops the processes, removes the three volumes
and the five files, and is a first run. The stack and its files belong to the working tree that has
`main` checked out (the contract package's `find_stack_tree`): in a Git worktree `./dev up` takes
the claim and starts nothing, `./dev up --fresh` and `./dev restart` refuse (exit 2).

A machine has one stack, and a session takes it with the claim file `stack-claim.md` of the ledger
(`DEV_LEDGER_DIR`, or the `.ledger` folder above the repository: the hooks' `find_ledger`). A
session is its working tree (A9: one working tree holds one session); the claim names the tree,
and the agent when `DEV_AGENT` is set. `./dev up` takes it, or refuses one that another session
holds; `./dev restart` refuses while another holds it; `./dev accept` takes it for its walk and
gives it back after when it took it, and while another holds it waits, trying every 5 seconds, at
most 30 minutes (`DEV_CLAIM_WAIT_SECONDS`, for a walk of that wait), then exits 2 naming the
holder; `./dev down` gives it back (15.2; 02's BUILD-QUESTIONS.md, entry 24). The file is created
exclusively, so of two sessions taking it at once one holds it. A `DEV_CLAIM_WAIT_SECONDS` that is
not a whole number of seconds, or a `DEV_LEDGER_DIR` that names no folder, is refused. With no
ledger (CI, which runs one session) no claim is taken, and `./dev up` says so.

The project, the volumes, the Temporal image and temporal-store's login are the compose file's,
read with `docker compose config`. Ports: 7.4's are the defaults (55432, 7233, 8333). A first run
that finds one taken takes the next free one and writes it into `local.env`, which compose reads
(John's ruling, 2026-11-29). After the services, `./dev up` runs the installer
(`mission_control.bootstrap.install`, 01's 7.9) and then starts the four processes of 01's 7.8. The
processes are found by their command line, so neither `./dev up` nor `./dev restart` writes a file
to find them by. Each writes the process's log, `deployments/local/.generated/logs/<process>.log`,
appended, and the seed folder it reads into `.generated/processes.json`, which `./dev status`
shows and `./dev down` removes (MCB-16; 02's build questions, entry 71); `--fresh`
also removes the owner's `missionctl` profile, whose credential the removed key signed. Runs in the
repository's environment (`uv run`): it needs psycopg, temporalio, botocore and the contract
package. Exit codes: 0 done, 1 failed (the line names what: the stack not up among them), 2 usage,
or a worktree's `up --fresh` and `restart`, 3 not ready (no Docker).
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import functools
import hashlib
import json
import os
import secrets
import shutil
import signal
import socket
import string
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any, TypeGuard
from urllib.parse import quote, unquote, urlsplit

import psycopg
from psycopg import sql

from mission_control_db_contract import ContractError
from mission_control_db_contract.disposable import (
    build_superuser_url,
    find_generated_folder,
    find_stack_tree,
    read_env_file,
)
from mission_control_db_contract.install import read_held_version
from mission_control_db_contract.sources import LOGINS

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "hooks"))
from commit_owed import LedgerError, find_ledger  # noqa: E402 (the hooks' folder is not a package)

FILES = (
    "local.env",
    "installation.yaml",
    "postgres.env",
    "object-storage.env",
    "object-storage-key.json",
)
INSTALLATION = "belllabs-local"
NAMESPACE = "mission-control"
SEARCH_ATTRIBUTES = ("McRun", "McAddress", "McKind")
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
CLAIM = "stack-claim.md"
# The processes that read the seed folder (`./dev up --seed`): the catalog and the sessions.
SEEDED = frozenset({"api", "work"})
# Each started process's seed folder, as `./dev status` shows it (`record_seed`).
PROCESSES_FILE = "processes.json"
# How a walk waits for a claim another session holds: a starting value (02's BUILD-QUESTIONS.md,
# entry 24). `DEV_CLAIM_WAIT_SECONDS` shortens the wait, for the walk of that wait.
CLAIM_POLL_SECONDS = 5.0
CLAIM_WAIT_SECONDS = 30 * 60.0


class StackError(Exception):
    """`./dev` prints `dev: <it>` and exits 1."""


def say(message: str) -> None:
    print(f"dev: {message}", file=sys.stderr, flush=True)


# ------------------------------------------------------------------------------ the trees


def find_tree() -> Path:
    """The working tree that has `main` checked out: the stack and its files are that tree's."""
    return find_stack_tree(ROOT)


def find_compose_file() -> Path:
    return find_tree() / "deployments" / "local" / "compose.yaml"


def name_login_setting(login: str) -> str:
    """The setting of `local.env` that holds a login's URL: `MC_DATABASE_URL_<LOGIN>` (01, 8)."""
    return f"MC_DATABASE_URL_{login.removeprefix('mc_').upper()}"


# --------------------------------------------------------------------------- the files


def write_private(path: Path, text: str) -> None:
    """Write under a temporary name, then rename, so a file that exists is whole; 0600 on POSIX."""
    with tempfile.NamedTemporaryFile(
        mode="w", dir=path.parent, encoding="utf-8", newline="\n", delete_on_close=False
    ) as stream:
        stream.write(text)
        stream.close()
        Path(stream.name).replace(path)


def make_random_text(length: int, alphabet: str) -> str:
    return "".join(secrets.choice(alphabet) for _ in range(length))


def is_port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def choose_port(default: int, taken: set[int]) -> int:
    for port in range(default, default + 200):
        if port not in taken and is_port_free(port):
            taken.add(port)
            return port
    raise StackError(f"no free port from {default} to {default + 199}")


def write_generated_files(
    folder: Path, *, synthetic: bool = False, reserved: frozenset[int] = frozenset()
) -> None:
    """The five files of a first run, written before the services start (02, 7.4; 07, 7.7)."""
    folder.mkdir(parents=True, exist_ok=True)
    taken = set(reserved)
    ports = {name: choose_port(default, taken) for name, default in DEFAULT_PORTS.items()}
    for name, default in DEFAULT_PORTS.items():
        if ports[name] != default:
            say(f"port {default} ({name}) is taken; using {ports[name]}")
    alphabet = string.ascii_letters + string.digits
    passwords = {login: make_random_text(32, alphabet) for login in (*LOGINS, "mc_admin")}
    pg = ports["MC_LOCAL_POSTGRES_PORT"]

    def build_url(login: str) -> str:
        secret = quote(passwords[login], safe="")
        return f"postgresql://{login}:{secret}@127.0.0.1:{pg}/mission_control"

    bucket = f"mc-{INSTALLATION}-custody"
    key_id = make_random_text(20, string.ascii_uppercase + string.digits)
    secret = make_random_text(40, alphabet)
    key_file = folder / "object-storage-key.json"
    settings = {
        "MC_INSTALLATION": INSTALLATION,
        **{name_login_setting(login): build_url(login) for login in LOGINS},
        "MC_DATABASE_URL_ADMIN": build_url("mc_admin"),
        "MC_TEMPORAL_ADDRESS": f"127.0.0.1:{ports['MC_LOCAL_TEMPORAL_PORT']}",
        "MC_TEMPORAL_NAMESPACE": NAMESPACE,
        "MC_API_BIND": f"127.0.0.1:{ports['api']}",
        "MC_INGRESS_BIND": f"127.0.0.1:{ports['ingress']}",
        "MC_SCHEDULER_HEALTH_BIND": f"127.0.0.1:{ports['scheduler']}",
        "MC_WORK_HEALTH_BIND": f"127.0.0.1:{ports['work']}",
        "MC_API_URL": f"http://127.0.0.1:{ports['api']}",
        "MC_PAGES_ORIGIN": f"http://localhost:{ports['api']}",
        "MC_PAGE_KEY_FILE": str(folder / "page-key.json"),
        "MC_AGENT_SLOTS": "4",
        "MC_ISSUER": f"mc:{INSTALLATION}",
        "MC_ISSUER_JWKS": str(folder / "issuer-jwks.json"),
        "MC_ISSUER_KEY_FILE": str(folder / "issuer-key.json"),
        "MC_INSTALLATION_FILE": str(folder / "installation.yaml"),
        "MC_PRODUCTION": "false",
        "MC_OBJECT_STORAGE_URL": f"http://127.0.0.1:{ports['MC_LOCAL_OBJECT_STORAGE_PORT']}",
        "MC_PROVIDER_TABLE_DIR": str(find_tree() / "src/mission_control/domain/search/table_data"),
        "MC_OBJECT_STORAGE_REGION": "us-east-1",
        "MC_OBJECT_STORAGE_BUCKET": bucket,
        "MC_OBJECT_STORAGE_ACCESS_KEY_FILE": str(key_file),
        # Read by compose only, for the published ports.
        **{name: str(ports[name]) for name in DEFAULT_PORTS if name.startswith("MC_LOCAL_")},
    }
    local_env = "# Written by the first ./dev up (02, 7.4). Never committed.\n" + "".join(
        f"{key}={value}\n" for key, value in settings.items()
    )
    subject = "cloud-reviewer" if synthetic else "john"
    seed = (
        f"installation: {INSTALLATION}\n"
        "tenant:\n"
        f"  id: {uuid.uuid4()}\n"
        "  application: ai-engineer\n"
        f"  slug: {subject}\n"
        "owner:\n"
        f"  principal: {uuid.uuid4()}\n"
        f"  subject: {subject}\n"
    )
    write_private(
        key_file, json.dumps({"access_key_id": key_id, "secret_access_key": secret}) + "\n"
    )
    write_private(
        folder / "object-storage.env",
        f"AWS_ACCESS_KEY_ID={key_id}\nAWS_SECRET_ACCESS_KEY={secret}\nS3_BUCKET={bucket}\n",
    )
    write_private(folder / "postgres.env", f"POSTGRES_PASSWORD={make_random_text(32, alphabet)}\n")
    write_private(folder / "installation.yaml", seed)
    from mission_control.adapters.local.local_issuer_keys import generate_issuer_key

    write_private(folder / "page-key.json", json.dumps(generate_issuer_key()) + "\n")
    write_private(folder / "local.env", local_env)


def write_import_sources(tree: Path, folder: Path) -> Path | None:
    """Write `import-sources.toml` naming Knowledge Services' skills, when its checkout is beside
    this tree; return the file, or None when there is no such checkout (no source, then).

    The file is catalog_import's sources file (`MC_IMPORT_SOURCES_FILE`): a caller names the source
    `knowledge_services`, never a path. Another place is configured by editing the file or the
    setting; `./dev up` leaves a setting that is already there.
    """
    skills = (tree / ".." / "agent-knowledge-services" / "skills").resolve()
    if not (skills / "manifest.json").is_file():
        return None
    sources = folder / "import-sources.toml"
    write_private(
        sources,
        "# The sources catalog_import may read, by name. A caller names a source; never a path.\n"
        "# Written by ./dev up (U20); never committed.\n"
        "[knowledge_services]\n"
        'format = "knowledge-skill-catalog/v2"\n'
        f"skills = {json.dumps(skills.as_posix())}\n"
        'collection = "knowledge-services"\n',
    )
    return sources


def read_generated_files(folder: Path) -> bool:
    """True on a first run (none of the five); raises when some are there and not all."""
    present = [name for name in FILES if (folder / name).is_file()]
    if not present:
        return True
    missing = [name for name in FILES if name not in present]
    if missing:
        raise StackError(
            f"deployments/local/.generated/{missing[0]} is missing while other generated files"
            " exist; ./dev up --fresh writes them anew"
        )
    return False


# ------------------------------------------------------------------------------ compose


@functools.cache
def read_compose_config() -> dict[str, Any]:
    """The compose file as `docker compose config` resolves it, without the generated files."""
    done = subprocess.run(
        ["docker", "compose", "-f", str(find_compose_file()), "config", "--format", "json",
         "--no-interpolate", "--no-env-resolution"],
        capture_output=True, text=True, encoding="utf-8", check=False,
    )  # fmt: skip
    if done.returncode != 0:
        raise StackError(f"docker compose config failed: {done.stderr.strip()}")
    config: dict[str, Any] = json.loads(done.stdout)
    return config


def read_project() -> str:
    return str(read_compose_config()["name"])


def find_exit_user() -> str | None:
    """The user the exit's container runs as, `<uid>:<gid>`, given to compose as `MC_EXIT_USER`
    (compose.yaml, service `exit`); None for the image's own unprivileged user, 10002.

    The exit reads two files `./dev up` writes with `write_private`, its authority and the secrets
    key, mounted read-only into `/run/secrets/`. On POSIX they are 0600 and owned by the user who
    runs `./dev up` (on a CI runner uid 1001), so in the container only that uid can read them:
    the exit runs as that user, and the files are never made readable by others. Docker Desktop on
    Windows does not carry the file's mode into the container, so there the image's user stays.
    The image's `/app` is readable by every user and the exit writes only in its own folder of
    `/tmp` (`exit_process.serve`), so any uid runs it. Run as root, the exit runs as root. Rootless
    Docker maps uids again and is not handled here."""
    if os.name != "posix":
        return None
    return f"{os.getuid()}:{os.getgid()}"


def _public_build_client(env: dict[str, str], folder: str) -> dict[str, str]:
    """Use a fresh Docker CLI config for public base images on the same local engine.

    Some Docker Desktop installations need the platform config to select the
    original named pipe or discover Compose. Never switch contexts to build.
    """

    def query(client: dict[str, str], *args: str) -> str:
        result = subprocess.run(
            ["docker", *args], env=client, capture_output=True, text=True, check=False, timeout=25
        )
        return result.stdout.strip() if result.returncode == 0 else ""

    endpoint = ("context", "inspect", "--format", "{{.Endpoints.docker.Host}}")
    local = query(env, *endpoint)
    if not local.startswith(("unix:///", "npipe:////./pipe/")):
        raise StackError("cloud build requires a local engine")
    isolated = {**env, "DOCKER_CONFIG": folder}
    if query(isolated, *endpoint) != local:
        return env
    if not query(isolated, "compose", "version") or not query(isolated, "buildx", "version"):
        return env
    identity = ("info", "--format", "{{.ID}}")
    expected = query(env, *identity)
    if not expected or query(isolated, *identity) != expected:
        raise StackError("cloud build engine identity changed")
    return isolated


def compose(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    project = read_project()
    config = find_compose_file()
    command = ["docker", "compose", "--project-name", project, "-f", str(config)]
    if project.startswith("mc-disposable-") and os.environ.get("DEV_MC_CLOUD_SUBNET"):
        command.extend(["-f", str(config.with_name("compose.cloud-subnet.yaml"))])
    command.extend(["--env-file", str(find_generated_folder(ROOT) / "local.env"), *args])
    user = find_exit_user()
    env = None if user is None else {**os.environ, "MC_EXIT_USER": user}
    if project.startswith("mc-disposable-") and "--build" in args:
        with tempfile.TemporaryDirectory(prefix="mc-public-build-") as folder:
            client = _public_build_client(env or dict(os.environ), folder)
            done = subprocess.run(command, capture_output=True, text=True, check=False, env=client)
    else:
        done = subprocess.run(command, capture_output=True, text=True, check=False, env=env)
    if check and done.returncode != 0:
        raise StackError(f"docker compose {' '.join(args)} failed: {done.stderr.strip()}")
    return done


def compose_down_with_volumes() -> None:
    """Remove the stack's containers and its three volumes, and nothing of any other project."""
    if (find_generated_folder(ROOT) / "local.env").is_file():
        compose("down", "--volumes", "--remove-orphans")
        return
    subprocess.run(
        ["docker", "compose", "--project-name", read_project(), "-f", str(find_compose_file()),
         "down", "--volumes", "--remove-orphans"],
        capture_output=True, text=True, check=False,
        env={**os.environ, "MC_LOCAL_POSTGRES_PORT": "1", "MC_LOCAL_TEMPORAL_PORT": "1",
             "MC_LOCAL_OBJECT_STORAGE_PORT": "1"},
    )  # fmt: skip
    # With no env file compose may refuse the project: remove its volumes by their names.
    for volume in read_compose_config().get("volumes", {}).values():
        subprocess.run(["docker", "volume", "rm", "-f", str(volume["name"])],
                       capture_output=True, check=False)  # fmt: skip


def wait_for(service: str, attempt: Callable[[], bool], seconds: float = WAIT_SECONDS) -> None:
    """Try once a second; after `seconds` without success, fail naming the service and the last
    cause an attempt raised."""
    deadline = time.monotonic() + seconds
    cause = ""
    while True:
        try:
            if attempt():
                return
            cause = ""
        except StackError:
            raise
        except Exception as error:  # any failure of an attempt: its cause is kept, and named
            cause = f"{type(error).__name__}: {error}".strip()
        if time.monotonic() > deadline:
            named = f"the service {service} did not answer within {int(seconds)} seconds"
            raise StackError(f"{named}: {cause}" if cause else named)
        time.sleep(1)


def apply_temporal_schema() -> None:
    """Temporal's schema on temporal-store, in the admin-tools image of the temporal service's
    version, with temporal-store's login (02's BUILD-QUESTIONS, 14)."""
    config = read_compose_config()
    store = config["services"]["temporal-store"]["environment"]
    tag = str(config["services"]["temporal"]["image"]).rpartition(":")[2]
    network = config["networks"]["default"]["name"]
    script = find_compose_file().parent / "temporal" / "setup-schema.sh"
    done = subprocess.run(
        ["docker", "run", "--rm", "--network", network,
         "-e", "POSTGRES_SEEDS=temporal-store", "-e", f"POSTGRES_USER={store['POSTGRES_USER']}",
         "-e", f"SQL_PASSWORD={store['POSTGRES_PASSWORD']}", "-e", "DB_PORT=5432",
         "-v", f"{script}:/setup-schema.sh:ro", "--entrypoint", "sh",
         f"temporalio/admin-tools:{tag}", "/setup-schema.sh"],
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    if done.returncode != 0:
        raise StackError(
            f"Temporal's schema on temporal-store failed: {done.stderr.strip()[-800:]}"
        )


# ----------------------------------------------------------------------- the services


def is_postgres_answering() -> bool:
    with psycopg.connect(build_superuser_url(ROOT), connect_timeout=3) as connection:
        connection.execute("SELECT 1")
    return True


def make_admin(env: dict[str, str]) -> None:
    """The role mc_admin (CREATEROLE, no SUPERUSER) and the database it owns (01, section 8)."""
    password = unquote(urlsplit(env["MC_DATABASE_URL_ADMIN"]).password or "")
    with psycopg.connect(build_superuser_url(ROOT), autocommit=True) as connection:
        if (
            connection.execute("SELECT 1 FROM pg_roles WHERE rolname = 'mc_admin'").fetchone()
            is None
        ):
            create = sql.SQL("CREATE ROLE mc_admin LOGIN CREATEROLE NOSUPERUSER PASSWORD {}")
            connection.execute(create.format(sql.Literal(password)))
        exists = connection.execute(
            "SELECT 1 FROM pg_database WHERE datname = 'mission_control'"
        ).fetchone()
        if exists is None:
            connection.execute("CREATE DATABASE mission_control OWNER mc_admin")


async def _make_temporal_ready(address: str, namespace: str) -> None:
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
        retention.FromTimedelta(dt.timedelta(days=3))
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


def make_temporal_ready(env: dict[str, str]) -> None:
    """The namespace answers, made when absent, with the three keyword search attributes (05)."""
    address, namespace = env["MC_TEMPORAL_ADDRESS"], env["MC_TEMPORAL_NAMESPACE"]

    def attempt() -> bool:
        asyncio.run(_make_temporal_ready(address, namespace))
        return True

    wait_for("temporal", attempt)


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


def run_installer(env: dict[str, str]) -> str:
    """The installer, `mission_control.bootstrap.install` (01, 7.9): the contract package's
    install of the version the release serves, each login's password from local.env, the first
    tenant, the issuer's keys and the owner's `missionctl` profile. Its refusal is printed and the
    run fails; on success, the schema version and what it did."""
    done = subprocess.run(
        [sys.executable, "-X", "utf8", "-m", "mission_control.bootstrap.install", "install"],
        cwd=find_tree(), env={**os.environ, **env}, capture_output=True, text=True,
        encoding="utf-8", errors="replace", check=False,
    )  # fmt: skip
    if done.returncode != 0:
        raise StackError(f"the installer refused: {done.stderr.strip()[-1500:]}")
    outcome = json.loads(done.stdout.strip().splitlines()[-1])
    say(f"the installer: schema {outcome['schema_version']} {outcome['schema']},"
        f" keys {outcome['keys']}, profile {outcome['profile']}")  # fmt: skip
    return str(outcome["schema_version"])


# ----------------------------------------------------------------------- the processes


def is_process_built(process: str) -> bool:
    module = PROCESSES[process][0]
    return (find_tree() / "src" / Path(*module.split("."))).with_suffix(".py").is_file()


def process_marker(tree: Path) -> str:
    path = os.path.normcase(str(tree.resolve()))
    return "mc_stack=" + hashlib.sha256(os.fsencode(path)).hexdigest()


def find_process_ids(process: str) -> list[int]:
    """Find this checkout's workers, including older launches without its Python -X marker."""
    module = PROCESSES[process][0]
    tree = find_tree()
    marker = process_marker(tree)
    if os.name == "nt":
        shell = shutil.which("pwsh") or shutil.which("powershell") or "powershell"
        listing = (
            "Get-CimInstance Win32_Process | ForEach-Object { "
            "'{0} {1} {2}' -f $_.ProcessId, $_.ParentProcessId, $_.CommandLine }"
        )
        command = [shell, "-NoProfile", "-NonInteractive", "-Command", listing]
    else:
        command = ["ps", "-ww", "-eo", "pid=,ppid=,args="]
    done = subprocess.run(
        command, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False
    )
    if done.returncode != 0:
        raise StackError(f"could not list the processes: {done.stderr.strip()}")
    found: set[int] = set()
    children: dict[int, int] = {}
    for line in done.stdout.splitlines():
        fields = line.split(maxsplit=2)
        if len(fields) != 3:
            continue
        pid, parent, args = fields
        if not pid.isdigit() or not parent.isdigit() or args.split()[-2:] != ["-m", module]:
            continue
        if marker in args.split():
            found.add(int(pid))
        elif "mc_stack=" not in args and args.endswith(f" -X utf8 -m {module}"):
            # Before the marker, start_process used the checkout's interpreter and cwd.
            executable = Path(args.split(" -X utf8 ", 1)[0].strip().strip('"'))
            if not executable.name.lower().startswith("python"):
                continue
            venv_bin = tree / ".venv" / ("Scripts" if os.name == "nt" else "bin")
            same_cwd = os.name != "nt" and (Path("/proc") / pid / "cwd").resolve() == tree
            if executable.parent == venv_bin or same_cwd:
                found.add(int(pid))
            # A Windows venv launcher starts the shared interpreter as its child.
            children[int(pid)] = int(parent)
    return sorted(found | {pid for pid, parent in children.items() if parent in found})


def _control_options(process: str, control: Path | None) -> list[str]:
    """Give one Windows lab role a fresh stop marker, without a network control endpoint."""
    if control is None:
        return []
    nonce = uuid.uuid4().hex
    write_private(control / f"{process}.instance", nonce)
    return ["-X", f"mc_dev_stop={nonce}"]


def _request_drain(process: str, control: Path) -> None:
    instance = control / f"{process}.instance"
    if instance.is_symlink() or not instance.is_file():
        raise StackError(f"{process} has no private shutdown identity")
    try:
        nonce = uuid.UUID(hex=instance.read_text(encoding="ascii")).hex
    except ValueError as error:
        raise StackError(f"{process} shutdown identity changed") from error
    write_private(control / f"{process}.{nonce}.stop", "stop\n")


def _signal_processes(pids: set[int]) -> None:
    for pid in pids:
        try:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, check=False
                )
            else:
                os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass


def stop_process(process: str, *, control: Path | None = None) -> None:
    """Request a normal stop and wait for the original workers to leave."""
    pids = set(find_process_ids(process))
    if pids:
        if control is not None:
            _request_drain(process, control)
        else:
            _signal_processes(pids)
        # SIGTERM requests shutdown. The old listener may still answer while requests drain.
        # A zombie no longer has the module argv and cannot own a listening socket.
        deadline = time.monotonic() + WAIT_SECONDS
        while pids.intersection(find_process_ids(process)):
            if time.monotonic() >= deadline:
                raise StackError(f"{process} did not stop within {int(WAIT_SECONDS)} seconds")
            time.sleep(0.1)


def is_health_answering(bind: str) -> bool:
    try:
        with urllib.request.urlopen(f"http://{bind}/healthz", timeout=2) as reply:
            return bool(reply.status == 200)
    except (urllib.error.URLError, OSError):
        return False


def has_listener(bind: str) -> bool:
    """Only a new listener can prove readiness. The child validates malformed bind settings."""
    try:
        address = urlsplit(f"//{bind}")
        if address.hostname is None or address.port is None:
            return False
        with socket.create_connection((address.hostname, address.port), timeout=1):
            return True
    except (OSError, ValueError):
        return False


def start_process(
    process: str,
    env: dict[str, str],
    overrides: dict[str, str],
    *,
    control: Path | None = None,
    detached: bool = False,
) -> None:
    module, bind_setting = PROCESSES[process]
    if not is_process_built(process):
        raise StackError(f"the process {process} ({module}) is not built yet: it is MCB-3's")
    environment = {**os.environ, **env, **overrides}
    bind = environment[bind_setting]
    if has_listener(bind):
        raise StackError(f"cannot start {process}: {bind} already has a listener")
    new_group = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    # The process's log: its standard output and error, appended, in `.generated/logs/`.
    logs = find_generated_folder(ROOT) / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    with (logs / f"{process}.log").open("ab") as log:
        child = subprocess.Popen(
            [sys.executable, "-X", "utf8", "-X", process_marker(find_tree()),
             *_control_options(process, control), "-m", module],
            cwd=find_tree(), env=environment,
            stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
            creationflags=new_group if os.name == "nt" else 0,
            start_new_session=detached and os.name == "posix",
        )  # fmt: skip

    def ready() -> bool:
        status = child.poll()
        if status is not None:
            log = logs / f"{process}.log"
            raise StackError(
                f"{process} exited with status {status} before it became ready; see {log}"
            )
        return is_health_answering(bind)

    wait_for(process, ready)
    record_seed(process, environment.get("MC_SEED_DIR"))


def record_seed(process: str, seed: str | None) -> None:
    """Which seed folder a started process reads (`MC_SEED_DIR`, or the release's shipped seed),
    in `.generated/processes.json`, which `./dev status` shows. No other setting is written: an
    override of `./dev restart --set` may hold a key."""
    path = find_generated_folder(ROOT) / PROCESSES_FILE
    try:
        held = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    except ValueError:
        held = {}
    held[process] = {"seed": seed or "shipped", "started_at": dt.datetime.now(dt.UTC).isoformat()}
    write_private(path, json.dumps(held, indent=2) + "\n")


# --------------------------------------------------------------------------- the claim


def read_claim() -> tuple[Path | None, str | None, Path] | None:
    """The claim's working tree (None while the file names none yet), its agent (None when it
    names none) and its file; None when no claim stands or there is no ledger."""
    folder = find_ledger(ROOT)
    if folder is None or not (folder / CLAIM).is_file():
        return None
    fields = {}
    for line in (folder / CLAIM).read_text(encoding="utf-8").splitlines():
        key, _, value = line.partition(": ")
        fields[key.strip()] = value.strip()
    named = fields.get("Working tree")
    tree = Path(named).resolve() if named else None
    return tree, fields.get("Agent") or None, folder / CLAIM


def describe_holder(claim: tuple[Path | None, str | None, Path]) -> str:
    tree, agent, path = claim
    holder = f"the session of {tree}" if tree is not None else "a session still writing its claim"
    return holder + (f" ({agent})" if agent else "") + f", in {path}"


def is_held_by_another(
    claim: tuple[Path | None, str | None, Path] | None,
) -> TypeGuard[tuple[Path | None, str | None, Path]]:
    """True when the claim names another working tree, or none yet: a session is its working
    tree."""
    return claim is not None and claim[0] != ROOT


def refuse_another_claim() -> None:
    """Raise when another session holds the stack."""
    claim = read_claim()
    if is_held_by_another(claim):
        raise StackError(
            f"the local stack is claimed by {describe_holder(claim)}: wait for its walk, or"
            " remove the claim when that session is gone"
        )


def take_claim() -> str | None:
    """Take the claim, refusing one another session holds. The claim's text when this call wrote
    it; None when this session held it already, or there is no ledger (then no claim is taken).

    The file is created exclusively (`open(path, "x")`), so of two sessions taking it at once one
    writes it and the other finds it held."""
    refuse_another_claim()
    folder = find_ledger(ROOT)
    if folder is None:
        say("no ledger (DEV_LEDGER_DIR, or a .ledger folder above the repository): no claim taken")
        return None
    agent = os.environ.get("DEV_AGENT")
    text = (
        "# The local stack is taken (02, 7.4; 15.2)\n\n"
        f"Working tree: {ROOT}\n"
        + (f"Agent: {agent}\n" if agent else "")
        + f"Taken: {dt.datetime.now(dt.UTC).strftime('%Y-%m-%dT%H:%M:%SZ')}\n"
    )
    try:
        with (folder / CLAIM).open("x", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
    except FileExistsError:
        refuse_another_claim()  # another session took it first
        return None
    return text


def read_claim_wait_seconds() -> float:
    """CLAIM_WAIT_SECONDS, or `DEV_CLAIM_WAIT_SECONDS` when it is set; that must be a whole number
    of seconds."""
    named = os.environ.get("DEV_CLAIM_WAIT_SECONDS")
    if named is None:
        return CLAIM_WAIT_SECONDS
    if not named.isascii() or not named.isdigit():
        raise StackError(
            f"DEV_CLAIM_WAIT_SECONDS is {named!r}, not a whole number of seconds: set it to one,"
            " such as 60, or unset it for the wait of 30 minutes"
        )
    return float(named)


def wait_and_take_claim() -> str | None:
    """`./dev accept`'s claim: wait while another session holds it, trying every
    CLAIM_POLL_SECONDS, at most CLAIM_WAIT_SECONDS (or `DEV_CLAIM_WAIT_SECONDS`); then take it.
    Raises when the wait ends with the claim still another's. The claim's text when this call
    took it."""
    seconds = read_claim_wait_seconds()
    deadline = time.monotonic() + seconds
    claim = read_claim()
    if is_held_by_another(claim):
        say(f"the local stack is claimed by {describe_holder(claim)}: waiting")
    while is_held_by_another(claim):
        if time.monotonic() >= deadline:
            raise StackError(
                f"the local stack is still claimed by {describe_holder(claim)} after"
                f" {int(seconds)} seconds"
            )
        time.sleep(min(CLAIM_POLL_SECONDS, max(deadline - time.monotonic(), 0.0)))
        claim = read_claim()
    return take_claim()


def give_back_claim(text: str | None = None) -> None:
    """Remove this session's claim. Given the text `take_claim` wrote, only a claim of that whole
    text is removed, so a walk gives back only the claim it took."""
    claim = read_claim()
    if claim is None or is_held_by_another(claim):
        return
    if text is not None and claim[2].read_text(encoding="utf-8") != text:
        return
    claim[2].unlink()


# ------------------------------------------------------------------------------ verbs


# ----------------------------------------------------------------------- the database target
# Which PostgreSQL the four processes and the installer use (owner, 2026-12-09): the stack's own
# (`stack`, the default: compose's `postgres`, database `mission_control`), or a plane registered in
# tools/dev/planes.toml: a local stack on its port (such as `aieng-local`, the canonical AI Engineer
# database) or a remote one (such as `aieng-db`, only with --yes-remote). A plane is chosen once
# with `./dev up --database NAME` and kept in local.env (DEV_DATABASE_TARGET) until changed. On a
# plane the schema is the AI Engineer release's: this stack never installs or upgrades it there and
# refuses a plane whose Mission Control schema is not the version this release serves.

STACK_DATABASE = "stack"
DATABASE_TARGET = "DEV_DATABASE_TARGET"
STACK_ADMIN = "DEV_STACK_DATABASE_URL_ADMIN"


def read_target_admin(name: str, yes_remote: bool) -> tuple[dict[str, Any], dict[str, Any]]:
    """A registered plane and its admin connection, after the registry's own refusals."""
    sys.path.insert(0, str(ROOT / "tools" / "dev"))
    import planes

    registry = planes.load()
    try:
        plane = registry.plane(name)
        if plane.get("kind") != "postgres" or plane.get("posture") in ("retired", "protected"):
            raise StackError(
                f"--database {name}: a {plane.get('posture')} {plane.get('kind')} plane; "
                "the processes write, so name a disposable or protected-local postgres plane"
            )
        if plane.get("location") == "remote" and not yes_remote:
            raise StackError(f"--database {name} is remote: add --yes-remote, with the owner's go")
        credential = planes.resolve(registry, name, "admin")
        planes.guard_identity(name, plane, credential)
    except planes.PlaneError as error:
        raise StackError(f"--database {name}: {error.message} ({error.fix})") from None
    return plane, credential.connect


def build_login_url(login: str, password: str, connect: dict[str, Any], host: str) -> str:
    query = f"?sslmode={connect['sslmode']}" if connect.get("sslmode") else ""
    secret = quote(password, safe="")
    return f"postgresql://{login}:{secret}@{host}:{connect['port']}/{connect['dbname']}{query}"


def point_at_database(local_env: Path, env: dict[str, str], name: str, yes_remote: bool) -> str:
    """Rewrite local.env's database settings for the target named, keeping every password; for a
    plane, check that it holds the Mission Control schema this release serves. The target."""
    lines = local_env.read_text(encoding="utf-8").splitlines()
    values = dict(env)
    if STACK_ADMIN not in values:
        values[STACK_ADMIN] = values["MC_DATABASE_URL_ADMIN"]
    if name == STACK_DATABASE:
        stack = urlsplit(values[STACK_ADMIN])
        connect = {"port": stack.port, "dbname": "mission_control"}
        host, admin = "127.0.0.1", values[STACK_ADMIN]
    else:
        plane, connect = read_target_admin(name, yes_remote)
        host = str(connect["host"])
        admin = build_login_url(str(connect["user"]), str(connect["password"]), connect, host)
        with psycopg.connect(admin, connect_timeout=10) as connection:
            held = read_held_version(connection)
        from mission_control.bootstrap.install import choose_version

        served = choose_version()
        if held != served:
            fix = (
                "install it with aiengineer/agent-engineer-db-contract's install-ai-engineer.mjs"
                if held is None
                else "bring the plane to the AI Engineer release that pins it, or this tree to it"
            )
            raise StackError(
                f"--database {name} holds Mission Control schema {held}; this release serves "
                f"{served}: {fix}"
            )
        say(f"database: plane {name} ({plane.get('location')}), Mission Control schema {held}")
    for login in LOGINS:
        setting = name_login_setting(login)
        if setting in values:
            password = unquote(urlsplit(values[setting]).password or "")
            values[setting] = build_login_url(login, password, connect, host)
    values["MC_DATABASE_URL_ADMIN"] = admin
    values[DATABASE_TARGET] = name
    written = {key for key in values if key not in env}
    out = []
    for line in lines:
        key = line.partition("=")[0]
        out.append(f"{key}={values[key]}" if key in values and "=" in line else line)
    out.extend(f"{key}={values[key]}" for key in sorted(written))
    write_private(local_env, "\n".join(out) + "\n")
    env.clear()
    env.update(values)
    return name


def up(
    fresh: bool,
    seed: Path | None = None,
    database: str | None = None,
    yes_remote: bool = False,
    *,
    control: Path | None = None,
    preserve: bool = False,
    detached: bool = False,
) -> int:
    tree = find_tree()
    folder = find_generated_folder(ROOT)
    if tree != ROOT:
        if fresh:
            say(f"this is a worktree: the stack is the main tree's ({tree}); --fresh runs there")
            return 2
        take_claim()
        say(f"this is a worktree: the stack is the tree {tree}'s; claimed, nothing started here")
        return 0 if (folder / "local.env").is_file() else 1
    if shutil.which("docker") is None:
        say("docker is not on PATH: start Docker Desktop")
        return 3
    take_claim()
    if fresh:
        # A fresh stack removes its volumes, the object storage among them. On a shared database
        # (a plane) that drops the bytes of every blob the database still lists (2026-12-10:
        # acceptance 08 lost 188 of aieng-local's blobs). Leave the plane first, by name.
        current = (
            read_env_file(folder / "local.env").get("DEV_DATABASE_TARGET", "stack")
            if (folder / "local.env").is_file()
            else "stack"
        )
        if current != "stack" and database != "stack":
            say(
                f"--fresh refused: the stack is on the shared database {current}, whose blobs "
                "live in this stack's object storage; `./dev up --fresh --database stack` leaves it"
            )
            return 2
        for process in PROCESSES:
            stop_process(process)
        compose_down_with_volumes()
        for name in (
            *FILES,
            "issuer-jwks.json",
            "issuer-key.json",
            "issuer-key.pem",
            PROCESSES_FILE,
        ):
            (folder / name).unlink(missing_ok=True)
        # The owner's profile holds a credential of the issuer key just removed: the installer
        # writes it anew (01, 7.9 steps 7 and 8).
        (Path.home() / ".missionctl" / f"{INSTALLATION}.json").unlink(missing_ok=True)
    first = read_generated_files(folder)
    if first:
        write_generated_files(folder)
        say("a first run: wrote the five files of deployments/local/.generated/")
    # Upgrade existing step-1 installations in place, keeping their keys, ports and volumes.
    local_env = folder / "local.env"
    env = read_env_file(local_env)
    if "MC_PROVIDER_TABLE_DIR" not in env:
        directory = tree / "src/mission_control/domain/search/table_data"
        env["MC_PROVIDER_TABLE_DIR"] = str(directory)
        write_private(
            local_env,
            local_env.read_text(encoding="utf-8").rstrip()
            + f"\nMC_PROVIDER_TABLE_DIR={directory}\n",
        )
    if "MC_IMPORT_SOURCES_FILE" not in env and (sources := write_import_sources(tree, folder)):
        env["MC_IMPORT_SOURCES_FILE"] = str(sources)
        write_private(
            local_env,
            local_env.read_text(encoding="utf-8").rstrip()
            + f"\nMC_IMPORT_SOURCES_FILE={sources}\n",
        )
    if "MC_SECRETS_KEY_FILE" not in env:
        # 10, 7.5 rule 4: the secrets key file, written once for an installation, never printed.
        from mission_control.adapters.secret_store.value_cipher import mint_key_file_text

        key_file = folder / "secrets-key.json"
        if not key_file.exists():
            write_private(key_file, mint_key_file_text() + "\n")
        env["MC_SECRETS_KEY_FILE"] = str(key_file)
        write_private(
            local_env,
            local_env.read_text(encoding="utf-8").rstrip() + f"\nMC_SECRETS_KEY_FILE={key_file}\n",
        )
    exit_url = name_login_setting("mc_exit")
    if exit_url not in env:
        # The exit's login (10, 7.8), added to an installation written before it: the installer
        # sets its password to this one, as for every login.
        pg = urlsplit(env["MC_DATABASE_URL_ADMIN"]).port
        secret = make_random_text(32, string.ascii_letters + string.digits)
        add_missing_settings(
            local_env,
            env,
            {exit_url: f"postgresql://mc_exit:{secret}@127.0.0.1:{pg}/mission_control"},
        )
    target = point_at_database(
        local_env, env, database or env.get(DATABASE_TARGET, STACK_DATABASE), yes_remote
    )
    own = target == STACK_DATABASE
    retained = ("--no-recreate",) if preserve else ()
    compose("up", "--detach", "--wait", *retained, *(["postgres"] if own else []), "temporal-store",
            "object-storage")  # fmt: skip
    if own:
        wait_for("postgres", is_postgres_answering)
    apply_temporal_schema()
    compose("up", "--detach", *retained, "temporal")
    make_temporal_ready(env)
    if own:
        make_admin(env)
    wait_for("object-storage", lambda: head_bucket(env))
    version = run_installer(env)
    add_missing_settings(
        local_env,
        env,
        {
            "MC_SANDBOX_EXIT_CONTAINER": exit_container_name(),
            "MC_EXIT_AUTHORITY_CERT_FILE": str(folder / EXIT_AUTHORITY_CERT),
        },
    )
    start_exit(folder, env, preserve=preserve)
    started = []
    for process in PROCESSES:
        if is_process_built(process):
            stop_process(process, control=control)
            start_process(process, env, seeded(process, seed), control=control, detached=detached)
            started.append(process)
    if not started:
        say("the four processes are MCB-3's and are not built yet: none started")
    print(json.dumps({"stack": "up", "fresh": fresh, "first_run": first, "database": target,
                      "schema_version": version,
                      "processes": started, "seed": None if seed is None else str(seed)},
                     indent=2))  # fmt: skip
    return 0


# ------------------------------------------------------------------------------- the exit

EXIT_SERVICE = "exit"
EXIT_AUTHORITY = "exit-authority.pem"
EXIT_AUTHORITY_CERT = "exit-authority-cert.pem"
EXIT_ENV = "exit.env"
SECRETS_KEY = "secrets-key.json"
EXIT_FIXTURE = "exit-fixture"
# What the exit reads inside its container, where compose mounts the files (compose.yaml, `exit`).
EXIT_MOUNTS = {
    "MC_EXIT_AUTHORITY_FILE": f"/run/secrets/{EXIT_AUTHORITY}",
    "MC_SECRETS_KEY_FILE": f"/run/secrets/{SECRETS_KEY}",
}


def exit_container_name() -> str:
    """`mc-exit` for the local stack; a disposable stack's own name beside it, so two stacks run."""
    project = read_project()
    return "mc-exit" if project == "mission-control-local" else f"mc-exit-{project[-8:]}"


def add_missing_settings(local_env: Path, env: dict[str, str], settings: dict[str, str]) -> None:
    """Upgrade a `local.env` in place with settings it lacks, keeping every value it has."""
    missing = {k: v for k, v in settings.items() if k not in env}
    if missing:
        text = local_env.read_text(encoding="utf-8").rstrip() + "\n"
        write_private(local_env, text + "".join(f"{k}={v}\n" for k, v in missing.items()))
        env.update(missing)


def write_exit_authority(authority: Path, certificate: Path, installation: str) -> None:
    """The exit's authority, written once (7.8 rule 4): an RSA 2048 key in TraditionalOpenSSL PEM
    followed by its certificate, the shape the pinned mitmproxy reads (`certs.CertStore`); and the
    certificate alone, for the work process. Never overwritten."""
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization
    from mitmproxy import certs

    if not authority.exists():
        key, cert = certs.create_ca(
            organization=f"Mission Control {installation}", cn="Mission Control exit", key_size=2048
        )
        pem_key = key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        )
        pem_cert = cert.public_bytes(serialization.Encoding.PEM)
        write_private(authority, (pem_key + pem_cert).decode("ascii"))
    first = x509.load_pem_x509_certificates(authority.read_bytes())[0]
    certificate.write_bytes(first.public_bytes(serialization.Encoding.PEM))


def write_exit_files(folder: Path, env: dict[str, str], overrides: dict[str, str]) -> None:
    """The exit's authority (once), its certificate for the work process, and `exit.env` (10, 7.8
    rule 4; 7.12, the row for 02). The exit reaches PostgreSQL on the compose network as
    `postgres`."""
    write_exit_authority(
        folder / EXIT_AUTHORITY, folder / EXIT_AUTHORITY_CERT, env["MC_INSTALLATION"]
    )
    if not (folder / SECRETS_KEY).is_file():
        from mission_control.adapters.secret_store.value_cipher import mint_key_file_text

        write_private(folder / SECRETS_KEY, mint_key_file_text() + "\n")
    (folder / EXIT_FIXTURE).mkdir(exist_ok=True)
    url = urlsplit(env[name_login_setting("mc_exit")])
    password = quote(unquote(url.password or ""), safe="")
    if env.get(DATABASE_TARGET, STACK_DATABASE) == STACK_DATABASE:
        inside = f"postgresql://mc_exit:{password}@postgres:5432/mission_control"
    else:
        # A plane: the host's loopback is host.docker.internal from inside the exit's container.
        host = (
            "host.docker.internal" if url.hostname in ("127.0.0.1", "localhost") else url.hostname
        )
        query = f"?{url.query}" if url.query else ""
        inside = f"postgresql://mc_exit:{password}@{host}:{url.port}{url.path}{query}"
    settings = {
        "MC_INSTALLATION": env["MC_INSTALLATION"],
        "MC_DATABASE_URL_EXIT": inside,
        "MC_EXIT_BIND": "0.0.0.0:8080",
        "MC_EXIT_HEALTH_BIND": "127.0.0.1:8081",
        **EXIT_MOUNTS,
        "MC_PRODUCTION": env.get("MC_PRODUCTION", "false"),
        **overrides,
    }
    write_private(
        folder / EXIT_ENV,
        "# Written by ./dev up for the exit (10, 7.8). Never committed.\n"
        + "".join(f"{k}={v}\n" for k, v in settings.items()),
    )


def start_exit(
    folder: Path,
    env: dict[str, str],
    overrides: dict[str, str] | None = None,
    *,
    preserve: bool = False,
) -> None:
    """Build and start the exit; with `overrides` (`./dev restart exit --set`), for that start only,
    joined again to `mc-fixture` and every `mc-net-` network it served."""
    container = env["MC_SANDBOX_EXIT_CONTAINER"]
    joined = exit_networks(container)
    write_exit_files(folder, env, overrides or {})
    replacement = "--no-recreate" if preserve else "--force-recreate"
    compose("up", "--detach", "--build", replacement, "--wait", EXIT_SERVICE)
    for network in joined:
        subprocess.run(
            ["docker", "network", "connect", "--alias", "mc-exit", network, container],
            capture_output=True, text=True, check=False,
        )  # fmt: skip


def exit_networks(container: str) -> list[str]:
    """The sandbox and fixture networks the exit's container is joined to now."""
    done = subprocess.run(
        ["docker", "inspect", "--format", "{{json .NetworkSettings.Networks}}", container],
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    if done.returncode != 0:
        return []
    names = json.loads(done.stdout or "{}") or {}
    return [n for n in names if n.startswith("mc-net-") or n == "mc-fixture"]


def seeded(process: str, seed: Path | None) -> dict[str, str]:
    """The settings of `--seed`: the seed folder the API process's catalog and the work process's
    sessions read (MC_SEED_DIR), for those two; `./dev restart` without it returns to the release's
    shipped seed."""
    if seed is None or process not in SEEDED:
        return {}
    return {"MC_SEED_DIR": str(seed)}


def down() -> int:
    tree = find_tree()
    if tree != ROOT:
        give_back_claim()
        say(f"this is a worktree: the claim is given back; the stack is {tree}'s and stays up")
        return 0
    for process in PROCESSES:
        stop_process(process)
    if (find_generated_folder(ROOT) / "local.env").is_file():
        compose("down")
    (find_generated_folder(ROOT) / PROCESSES_FILE).unlink(missing_ok=True)
    give_back_claim()
    say("the local stack is down; its volumes stay (./dev up --fresh removes them)")
    return 0


def mint_agent(
    name: str,
    operations: list[str],
    items: list[str],
    publisher: bool = False,
    tool_profile: str | None = None,
) -> int:
    """`./dev agent NAME`: the installer's `--mint --agent NAME` with the stack's settings (01,
    7.9): a delegated agent principal and its `missionctl` profile,
    `<home>/.missionctl/<installation>-<name>.json`, whose token an outside agent sends as its
    bearer token to `POST /mcp` or to the API. `--tool-profile` and `--operation` pass through
    to the installer, which scopes the agent. A stand-in until step 3's sign-in."""
    local_env = find_generated_folder(ROOT) / "local.env"
    if not local_env.is_file():
        raise StackError("the local stack is not up: ./dev up")
    env = read_env_file(local_env)
    done = subprocess.run(
        [sys.executable, "-X", "utf8", "-m", "mission_control.bootstrap.install", "install",
         "--mint", "--publisher" if publisher else "--agent", name,
         *(arg for op in operations for arg in ("--operation", op)),
         *(("--tool-profile", tool_profile) if tool_profile else ()),
         *(arg for item in items for arg in ("--catalog-item", item))],
        cwd=find_tree(), env={**os.environ, **env}, capture_output=True, text=True,
        encoding="utf-8", errors="replace", check=False,
    )  # fmt: skip
    if done.returncode != 0:
        raise StackError(f"the installer refused: {done.stderr.strip()[-1500:]}")
    suffix = "publisher-" + name if publisher else name
    profile = f"{env['MC_INSTALLATION']}-{suffix}"
    print(json.dumps({
        "agent": name, "principal": done.stdout.strip().splitlines()[-1],
        "profile": profile, "file": str(Path.home() / ".missionctl" / f"{profile}.json"),
        "use": f"--profile {profile}; over MCP: POST {env['MC_API_URL']}/mcp with its token",
    }, indent=2))  # fmt: skip
    return 0


def restart(
    process: str, settings: list[str], *, control: Path | None = None, detached: bool = False
) -> int:
    overrides = {}
    for item in settings:
        if "=" not in item:
            say(f"--set takes KEY=VALUE, not {item}")
            return 2
        key, value = item.split("=", 1)
        overrides[key] = value
    tree = find_tree()
    if tree != ROOT:
        say(f"this is a worktree: the stack is the main tree's ({tree}); restart there")
        return 2
    refuse_another_claim()
    local_env = find_generated_folder(ROOT) / "local.env"
    if not local_env.is_file():
        raise StackError("the local stack is not up: ./dev up")
    if process == EXIT_SERVICE:
        start_exit(find_generated_folder(ROOT), read_env_file(local_env), overrides)
        say("exit is up and its health check answers inside its container")
        return 0
    stop_process(process, control=control)
    start_process(process, read_env_file(local_env), overrides, control=control, detached=detached)
    say(f"{process} is up and its health check answers 200")
    return 0


async def read_temporal_version(address: str) -> str:
    """Ask the selected Temporal service for its actual version."""
    from temporalio.api.workflowservice.v1 import GetSystemInfoRequest
    from temporalio.client import Client

    client = await Client.connect(address)
    info = await client.workflow_service.get_system_info(GetSystemInfoRequest())
    return str(info.server_version)


def print_versions() -> int:
    """The stack's versions, for `./dev accept`. Exit 2 when the stack does not answer, or while
    another session holds it."""
    try:
        refuse_another_claim()
    except (StackError, LedgerError) as error:
        say(str(error))
        return 2
    local_env = find_generated_folder(ROOT) / "local.env"
    if not local_env.is_file():
        say("the local stack is not up: ./dev up")
        return 2
    env = read_env_file(local_env)
    try:
        with psycopg.connect(
            env["MC_DATABASE_URL_ADMIN"], connect_timeout=3, autocommit=True
        ) as connection:
            postgresql = connection.execute("SHOW server_version").fetchone()
            contract = read_held_version(connection)
        temporal = asyncio.run(
            asyncio.wait_for(read_temporal_version(env["MC_TEMPORAL_ADDRESS"]), 5)
        )
        head_bucket(env)
    except Exception as error:  # any failure is "not up", and is named
        say(f"the local stack is not up: {error}".strip())
        return 2
    print(json.dumps({
        "postgresql": postgresql[0] if postgresql else None,
        "temporal_server": temporal,
        "contract": contract,
    }))  # fmt: skip
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="./dev", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="verb", required=True)
    raw = argparse.RawDescriptionHelpFormatter
    p_up = sub.add_parser(
        "up", help="start the local stack, run the installer, start the four processes",
        description="Examples:\n  ./dev up\n"
        "  ./dev up --seed tests/tables/compiler/fixtures/seed_f0   (the scripted model, $0)",
        formatter_class=raw,
    )  # fmt: skip
    p_up.add_argument("--fresh", action="store_true", help="remove the volumes and the files first")
    p_up.add_argument(
        "--database",
        metavar="TARGET",
        help="the PostgreSQL to use, kept in local.env until changed: `stack` (this stack's own,"
        " the default) or a postgres plane of tools/dev/planes.toml, e.g. aieng-local (the"
        " canonical AI Engineer database) or aieng-db (remote, with --yes-remote)",
    )
    p_up.add_argument(
        "--yes-remote", action="store_true", help="allow a remote --database, with the owner's go"
    )
    p_up.add_argument(
        "--seed",
        type=Path,
        metavar="DIR",
        help="start api and work on this seed folder (MC_SEED_DIR), e.g."
        " tests/tables/compiler/fixtures/seed_f0 for the scripted model",
    )
    sub.add_parser(
        "down", help="stop the local stack; the volumes stay",
        description="Example: ./dev down   (./dev up starts it again with its data)",
    )  # fmt: skip
    p_restart = sub.add_parser(
        "restart", help="start one process again",
        description="Examples:\n  ./dev restart work\n"
        "  ./dev restart api --set MC_SEED_DIR=tests/tables/compiler/fixtures/seed_f0\n"
        "Without --set MC_SEED_DIR the process reads the release's shipped seed, unless the"
        " shell sets MC_SEED_DIR.",
        formatter_class=raw,
    )  # fmt: skip
    p_restart.add_argument("process", choices=sorted([*PROCESSES, EXIT_SERVICE]))
    p_restart.add_argument("--set", action="append", default=[], metavar="KEY=VALUE")
    p_agent = sub.add_parser(
        "agent", help="mint an agent's credential and missionctl profile", formatter_class=raw,
        description="Example: ./dev agent coordinator   then  ./dev record RUN_ID --profile"
        " belllabs-local-coordinator, or its token as the bearer token of POST /mcp",
    )  # fmt: skip
    p_agent.add_argument("name", help="the agent's name, such as coordinator")
    p_agent.add_argument("--operation", action="append", default=[])
    p_agent.add_argument(
        "--tool-profile", help="composer, watcher or operator: the agent's MCP tools (U18)"
    )
    p_agent.add_argument("--catalog-item", action="append", default=[])
    p_publisher = sub.add_parser("publisher", help="mint a scoped fixture publisher")
    p_publisher.add_argument("name")
    p_publisher.add_argument("--catalog-item", action="append", required=True)
    sub.add_parser("versions", help="the stack's versions as JSON, for ./dev accept")
    sub.add_parser("claim", help="take the claim for a walk, waiting while another holds it")
    p_give_back = sub.add_parser("give-back", help="give back this session's claim")
    p_give_back.add_argument("--text", help="the claim's whole text, as `claim` printed it")
    args = parser.parse_args(argv)
    try:
        if args.verb == "up":
            if args.seed is not None and not args.seed.is_dir():
                say(f"--seed {args.seed} is not a folder")
                return 2
            return up(
                args.fresh,
                None if args.seed is None else args.seed.resolve(),
                args.database,
                args.yes_remote,
            )
        if args.verb == "down":
            return down()
        if args.verb == "restart":
            return restart(args.process, args.set)
        if args.verb == "agent":
            return mint_agent(
                args.name, args.operation, args.catalog_item, tool_profile=args.tool_profile
            )
        if args.verb == "publisher":
            return mint_agent(args.name, [], args.catalog_item, publisher=True)
        if args.verb == "claim":
            try:
                text = wait_and_take_claim()
            except (StackError, LedgerError) as error:
                say(str(error))
                return 2
            print(json.dumps({"taken": text is not None, "text": text}))
            return 0
        if args.verb == "give-back":
            give_back_claim(args.text)
            return 0
        return print_versions()
    except (StackError, ContractError, LedgerError) as error:
        say(str(error))
        return 1


if __name__ == "__main__":
    sys.exit(main())
