"""Guard the local stack used only by tools.dev.cloud. Never adopt another installation."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import io
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import psycopg
import yaml
from tools.dev import stack

from mission_control.adapters.local.provider_proxy import ProviderProxy
from mission_control.bootstrap.install import choose_version
from mission_control_db_contract.disposable import read_env_file
from mission_control_db_contract.install import read_held_version

ROOT = stack.ROOT
FOLDER = ROOT / "deployments/local/.generated"
SEED = ROOT / "tests/tables/compiler/fixtures/seed_f0"
# Explicit agent rights for the launch and its evidence only. Approval stays person-only.
AUTHOR = "cloud-author"
OPERATIONS = [
    "workflow_compose",
    "launch_submit",
    "launch_plan",
    "launch_approval",
    "launch_start",
    "run_show",
    "run_units",
    "run_output",
    "run_output_body",
    "run_entries",
]
ITEMS = ["transfer_profile:standard", "provider:deep_agents", "model:default"]
SERVICES = {"postgres", "temporal-store", "temporal", "object-storage", "exit"}
STACK_VERSION = "2.1.8"


class CloudRefused(Exception):
    """A safe, fixed refusal code for the cross-repo launcher."""


def require(condition: object, code: str) -> None:
    """Refuse on an unproven invariant without echoing untrusted input."""
    if not condition:
        raise CloudRefused(code)


def write_json(path: Path, data: object) -> None:
    """Keep local state private, including transient files."""
    require(not path.is_symlink(), "STATE_LINK")
    stack.write_private(path, json.dumps(data, sort_keys=True) + "\n")


def _private_entry(path: Path) -> None:
    require(not path.is_symlink() and not path.is_junction(), "STATE_LINK")
    if sys.platform != "win32":
        status = path.stat()
        require(
            status.st_uid == os.getuid() and not status.st_mode & 0o077, "PRIVATE_STATE_REQUIRED"
        )


def _task_at(state: Path) -> dict[str, Any]:
    """Match the launcher's envelope before touching generated settings or Docker."""
    require(state.is_absolute() and state.is_dir(), "STATE_REQUIRED")
    require(not state.resolve().is_relative_to(ROOT), "STATE_OUTSIDE_REPO_REQUIRED")
    for name in ("", "task.json", "mc", "ks"):
        _private_entry(state / name)
    task: dict[str, Any] = json.loads((state / "task.json").read_bytes())
    require(
        task["format"] == 1
        and re.fullmatch("disposable-belllabs-[a-f0-9]{16}", task["project"])
        and Path(task["state"]) == state
        and Path(task["roots"]["mc"]) == ROOT
        and Path(task["workspace"]) == Path(task["roots"]["db"]) / "workspace"
        and Path(task["workspace"]).is_absolute(),
        "TASK_MISMATCH",
    )
    require(task["release"] == "0.15.0" and choose_version() == STACK_VERSION, "PIN_DRIFT")
    require(
        task.get("providerProfile") in {None, "live"}
        and task.get("nativeProfile") in {None, "candidate"},
        "PROFILE_UNKNOWN",
    )
    return task


def _proxy(task: dict[str, Any], configure: bool) -> dict[str, str]:
    if not configure or not os.environ.get("MC_EGRESS_PROXY"):
        return {}
    require(
        task.get("providerProfile") == "live" and os.environ["MC_EGRESS_PROXY"] == "env",
        "LIVE_PROFILE_REQUIRED",
    )
    proxy = {
        key: os.environ[key]
        for key in ("MC_EGRESS_PROXY", "HTTPS_PROXY", "SSL_CERT_FILE")
        if key in os.environ
    }
    try:
        ProviderProxy.from_environment({**proxy, "MC_PRODUCTION": "false"})
    except ValueError as error:
        raise CloudRefused("PROXY_INVALID") from error
    return proxy


def docker(*args: str) -> str:
    """Run a bounded metadata query without streaming Docker diagnostics."""
    done = subprocess.run(
        ["docker", *args],
        capture_output=True,
        text=True,
        timeout=25,
        check=False,
    )
    require(done.returncode == 0, "DOCKER_UNAVAILABLE")
    return done.stdout.strip()


def _isolate(folder: Path, project: str) -> None:
    require(
        not os.environ.get("DOCKER_HOST")
        or os.environ["DOCKER_HOST"].startswith(("unix:///", "npipe:////./pipe/")),
        "LOCAL_DOCKER_REQUIRED",
    )
    keep = {
        "PATH",
        "SYSTEMROOT",
        "SYSTEMDRIVE",
        "COMSPEC",
        "PROGRAMDATA",
        "PROGRAMFILES",
        "TMP",
        "TEMP",
        "TMPDIR",
        "APPDATA",
        "LOCALAPPDATA",
        "PATHEXT",
        "WINDIR",
        "LANG",
        "LC_ALL",
        "VIRTUAL_ENV",
        "XDG_RUNTIME_DIR",
    }
    home = folder / "home"
    home.mkdir(mode=0o700, exist_ok=True)
    require(not home.is_symlink(), "STATE_LINK")
    docker_config = Path(os.environ.get("DOCKER_CONFIG", Path.home() / ".docker"))
    clean = {key: value for key, value in os.environ.items() if key.upper() in keep}
    clean.update(
        HOME=str(home),
        USERPROFILE=str(home),
        DOCKER_CONFIG=str(docker_config.resolve()),
        DEV_LEDGER_DIR=str(folder),
        COMPOSE_PROJECT_NAME=project,
        COMPOSE_DISABLE_ENV_FILE="1",
        DEV_MC_EXIT_IMAGE=f"mission-control-exit:{project}",
        PYTHONUTF8="1",
    )
    os.environ.clear()
    os.environ.update(clean)
    stack.read_compose_config.cache_clear()
    endpoint = docker("context", "inspect", "--format", "{{.Endpoints.docker.Host}}")
    require(endpoint.startswith(("unix:///", "npipe:////./pipe/")), "LOCAL_DOCKER_REQUIRED")


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _guard_addresses(env: dict[str, str], project: str) -> None:
    require(env.get(stack.DATABASE_TARGET, "stack") == "stack", "STACK_DATABASE_REQUIRED")
    require(env["MC_PRODUCTION"] == "false", "SYNTHETIC_ONLY")
    require(env["MC_INSTALLATION"] == stack.INSTALLATION, "INSTALLATION_CHANGED")
    for key, value in env.items():
        if key.startswith("MC_DATABASE_URL_") or key == stack.STACK_ADMIN:
            parsed = urlsplit(value)
            require(
                parsed.hostname == "127.0.0.1"
                and parsed.scheme == "postgresql"
                and parsed.port == int(env["MC_LOCAL_POSTGRES_PORT"])
                and parsed.path == "/mission_control"
                and not parsed.query
                and not parsed.fragment,
                "STACK_DATABASE_REQUIRED",
            )
    for _, bind in stack.PROCESSES.values():
        host, port = env[bind].split(":")
        require(host == "127.0.0.1" and 1024 <= int(port) <= 65535, "LOOPBACK_REQUIRED")
    require(
        env["MC_API_URL"] == "http://" + env["MC_API_BIND"]
        and env["MC_TEMPORAL_ADDRESS"] == "127.0.0.1:" + env["MC_LOCAL_TEMPORAL_PORT"]
        and env["MC_OBJECT_STORAGE_URL"]
        == "http://127.0.0.1:" + env["MC_LOCAL_OBJECT_STORAGE_PORT"],
        "LOOPBACK_REQUIRED",
    )
    expected_exit = "mc-exit-" + project[-8:]
    require(env.get("MC_SANDBOX_EXIT_CONTAINER", expected_exit) == expected_exit, "EXIT_CHANGED")


class CloudStack:
    """Pair one private task with one independent checkout and one Compose project."""

    def __init__(self, state: Path, *, create: bool = False, configure: bool = False):
        self.state = state
        self.task = _task_at(state)
        self.proxy = _proxy(self.task, configure)
        require(stack.find_tree() == ROOT and FOLDER.resolve() == FOLDER, "FRESH_CLONE_REQUIRED")
        self.folder = state / "mc"
        self.record = self.folder / "stack.json"
        require(not self.folder.is_symlink() and not self.record.is_symlink(), "STATE_LINK")
        marker = FOLDER / "cloud-project"
        if not self.record.exists():
            require(create and not FOLDER.exists(), "FRESH_CLONE_REQUIRED")
            self.folder.mkdir(mode=0o700, exist_ok=True)
            identifier = str(uuid4())
            FOLDER.mkdir(mode=0o700)
            stack.write_private(marker, identifier)
            with (
                contextlib.redirect_stdout(io.StringIO()),
                contextlib.redirect_stderr(io.StringIO()),
            ):
                stack.write_generated_files(FOLDER, synthetic=True)
            write_json(
                self.record,
                {
                    "id": identifier,
                    "root": str(ROOT),
                    "state": str(state),
                    "installation": _digest(FOLDER / "installation.yaml"),
                    "ks": self.task["installationId"],
                    "tenant": self.task["tenant"],
                    "providerProfile": self.task.get("providerProfile"),
                    "nativeProfile": self.task.get("nativeProfile"),
                    "proxied": bool(self.proxy),
                    "ksPort": self.task["ksPort"],
                },
            )
        for path in (
            self.record,
            FOLDER,
            marker,
            FOLDER / "installation.yaml",
            FOLDER / "local.env",
        ):
            _private_entry(path)
        self.claim = json.loads(self.record.read_bytes())
        require(
            str(UUID(self.claim["id"])) == self.claim["id"] == marker.read_text("ascii")
            and self.claim["root"] == str(ROOT)
            and self.claim["state"] == str(state)
            and self.claim["installation"] == _digest(FOLDER / "installation.yaml")
            and self.claim["ks"] == self.task["installationId"]
            and self.claim["tenant"] == self.task["tenant"]
            and self.claim.get("ksPort") == self.task["ksPort"]
            and self.claim.get("nativeProfile") == self.task.get("nativeProfile")
            and self.claim.get("providerProfile") == self.task.get("providerProfile")
            and (not configure or self.claim["proxied"] == bool(self.proxy)),
            "INSTALLATION_CHANGED",
        )
        self.project = "mc-disposable-" + self.claim["id"]
        self.seed = yaml.safe_load((FOLDER / "installation.yaml").read_bytes())
        require(self.seed["owner"]["subject"] == "cloud-reviewer", "SYNTHETIC_ONLY")
        self.env = read_env_file(FOLDER / "local.env")
        if "containers" in self.claim:
            require(_digest(FOLDER / "local.env") == self.claim["environment"], "SETTINGS_CHANGED")
        _guard_addresses(self.env, self.project)
        _isolate(self.folder, self.project)
        self._guard_project()
        self._guard_resources()

    def _guard_project(self) -> None:
        config = stack.read_compose_config()
        require(
            config["name"] == self.project
            and set(config["services"]) == SERVICES
            and all(
                not volume.get("external") and volume["name"].startswith(self.project + "_")
                for volume in config["volumes"].values()
            ),
            "COMPOSE_PROJECT_CHANGED",
        )

    def _guard_resources(self) -> None:
        label = "com.docker.compose.project=" + self.project
        containers = docker("ps", "-aq", "--no-trunc", "--filter", "label=" + label).splitlines()
        exit_ids = docker(
            "ps", "-aq", "--no-trunc", "--filter", "name=^/mc-exit-" + self.project[-8:] + "$"
        )
        require(not exit_ids or exit_ids in containers, "FOREIGN_EXIT")
        volumes = set(
            docker("volume", "ls", "-q", "--filter", "name=^" + self.project + "_").splitlines()
        )
        owned = set(docker("volume", "ls", "-q", "--filter", "label=" + label).splitlines())
        require(volumes == owned, "FOREIGN_VOLUME")
        if "containers" in self.claim:
            require(sorted(containers) == self.claim["containers"], "CONTAINER_ID_CHANGED")
            require(sorted(volumes) == self.claim["volumes"], "VOLUME_CHANGED")
        for container in containers:
            directory = docker(
                "inspect",
                "--format",
                '{{ index .Config.Labels "com.docker.compose.project.working_dir" }}',
                container,
            )
            require(Path(directory).resolve() == FOLDER.parent, "FOREIGN_CONTAINER")

    def prepare(self) -> None:
        """Install the pinned local stack or resume the same stopped services."""
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            if "containers" not in self.claim:
                require(stack.up(False, SEED, "stack") == 0, "STACK_START")
                self._guard_resources()
                label = "label=com.docker.compose.project=" + self.project
                containers = docker("ps", "-aq", "--no-trunc", "--filter", label).splitlines()
                volumes = docker("volume", "ls", "-q", "--filter", label).splitlines()
                require(len(containers) == len(SERVICES) and len(volumes) == 3, "INCOMPLETE_STACK")
                self.claim.update(
                    containers=sorted(containers),
                    volumes=sorted(volumes),
                    environment=_digest(FOLDER / "local.env"),
                )
                write_json(self.record, self.claim)
            else:
                stack.take_claim()
                stack.compose("start", "--wait", "--wait-timeout", "120")
                for process, (_, setting) in stack.PROCESSES.items():
                    if not stack.find_process_ids(process) or not stack.is_health_answering(
                        self.env[setting]
                    ):
                        # Wait for fresh KS attestation before starting with any grant.
                        settings = [f"MC_SEED_DIR={SEED}"] if process in stack.SEEDED else []
                        require(stack.restart(process, settings) == 0, "STACK_RESTART")
            require(stack.mint_agent(AUTHOR, OPERATIONS, ITEMS) == 0, "AUTHOR_GRANT")

    def settings(self, process: str) -> list[str]:
        """Start each role with only the files it consumes."""
        settings = [f"MC_SEED_DIR={SEED}"] if process in stack.SEEDED else []
        if process in {"api", "work"}:
            settings.extend(f"{key}={value}" for key, value in self.proxy.items())
        if process == "api":
            workspace = Path(self.task["workspace"])
            require(
                workspace.is_absolute()
                and workspace.name == "workspace"
                and (workspace / "manifest.json").is_file(),
                "WORKSPACE_REQUIRED",
            )
            settings.append(f"MC_SCHEMA_WORKSPACE_DIR={workspace.parent}")
        if (self.folder / "workflow.json").exists() and process in {"api", "work", "scheduler"}:
            settings.append(f"MC_KNOWLEDGE_WORKFLOW_FILE={self.folder / 'workflow.json'}")
        if process == "work" and (self.folder / "candidate.json").exists():
            settings.append(f"MC_KNOWLEDGE_BINDING_FILE={self.folder / 'candidate.json'}")
        if process in {"api", "work"} and (self.folder / "exports.json").exists():
            settings.append(f"MC_EXPORT_BINDINGS_FILE={self.folder / 'exports.json'}")
        return settings

    def bind(self) -> None:
        """Restart only the processes that read installed knowledge grants."""
        if self.bound() and not self.proxy:
            return
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            for process in ("scheduler", "work", "api"):
                require(stack.restart(process, self.settings(process)) == 0, "BIND_FAILED")
        self.claim["bound"] = _digest(FOLDER / stack.PROCESSES_FILE)
        write_json(self.record, self.claim)

    def bound(self) -> bool:
        """Check whether these exact process starts consumed the verified files."""
        return self.claim.get("bound") == _digest(FOLDER / stack.PROCESSES_FILE)

    def health(self) -> dict[str, Any]:
        """Prove the four host roles, pinned stores, Temporal and the sandbox exit."""
        services = stack.compose("ps", "--status", "running", "--services").stdout.splitlines()
        require(set(services) == SERVICES, "COMPOSE_INCOMPLETE")
        for process, (_, setting) in stack.PROCESSES.items():
            require(
                stack.find_process_ids(process) and stack.is_health_answering(self.env[setting]),
                f"{process.upper()}_UNAVAILABLE",
            )
        require(
            docker("inspect", "--format", "{{.State.Health.Status}}", stack.exit_container_name())
            == "healthy",
            "EXIT_UNHEALTHY",
        )
        require(stack.head_bucket(self.env), "CUSTODY_UNAVAILABLE")
        with psycopg.connect(self.env["MC_DATABASE_URL_ADMIN"], connect_timeout=5) as connection:
            connection.read_only = True
            require(read_held_version(connection) == STACK_VERSION, "STACK_RELEASE_DRIFT")
            require(connection.info.server_version // 10000 == 16, "POSTGRES_VERSION")
        temporal = asyncio.run(
            asyncio.wait_for(stack.read_temporal_version(self.env["MC_TEMPORAL_ADDRESS"]), 8)
        )
        require(temporal == "1.31.0", "TEMPORAL_VERSION")
        return {
            "stack": "ready",
            "project": self.project,
            "mc": STACK_VERSION,
            "temporal": temporal,
            "services": sorted(services),
            "processes": sorted(stack.PROCESSES),
        }

    def stop(self) -> None:
        """Stop our own listeners and containers, preserving identities and volumes."""
        stack.refuse_another_claim()
        for process in stack.PROCESSES:
            stack.stop_process(process)
        stack.compose("stop")
        stack.give_back_claim()
