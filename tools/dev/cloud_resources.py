"""Inspect the private MC Compose project without reading Docker environment fields.

The development launcher checks these identities before starting, resuming or stopping a stack.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

SERVICES = {"postgres", "temporal-store", "temporal", "object-storage", "exit"}
VOLUMES = {
    "postgres": ("postgres-data", "/var/lib/postgresql/data"),
    "temporal-store": ("temporal-data", "/var/lib/postgresql/data"),
    "object-storage": ("object-storage-data", "/data"),
}
PORTS = {
    "postgres": ("5432/tcp", "MC_LOCAL_POSTGRES_PORT"),
    "temporal": ("7233/tcp", "MC_LOCAL_TEMPORAL_PORT"),
    "object-storage": ("8333/tcp", "MC_LOCAL_OBJECT_STORAGE_PORT"),
}
IMAGES = {
    "postgres": "postgres:16",
    "temporal-store": "postgres:16",
    "object-storage": "chrislusf/seaweedfs:4.55",
    "temporal": "temporalio/server:1.31.0",
}


class CloudRefused(Exception):
    """A safe, fixed refusal code for the cross-repo launcher."""


def require(condition: object, code: str) -> None:
    """Refuse on an unproven invariant without echoing untrusted input."""
    if not condition:
        raise CloudRefused(code)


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


def _inspect(kind: str, names: list[str], fields: dict[str, str]) -> list[dict[str, Any]]:
    if not names:
        return []
    template = (
        "{"
        + ",".join(
            json.dumps(key) + ":{{json " + expression + "}}" for key, expression in fields.items()
        )
        + "}"
    )
    lines = docker(kind, "inspect", "--format", template, *names).splitlines()
    require(len(lines) == len(names), "INCOMPLETE_INSPECTION")
    return [json.loads(line) for line in lines]


def check_services(project: str, env: dict[str, str], services: dict[str, dict[str, Any]]) -> None:
    """Reject an unexpected image, restart or published address before creating anything."""
    require(set(services) == SERVICES, "COMPOSE_PROJECT_CHANGED")
    images = {**IMAGES, "exit": "mission-control-exit:" + project}
    for name, service in services.items():
        require(
            service["image"] == images[name]
            and service["restart"] == "no"
            and not service.get("privileged")
            and not service.get("network_mode"),
            "COMPOSE_PROJECT_CHANGED",
        )
        ports = service.get("ports") or []
        if name not in PORTS:
            require(not ports, "PORT_CHANGED")
            continue
        expected, setting = PORTS[name]
        require(
            len(ports) == 1
            and ports[0]["host_ip"] == "127.0.0.1"
            and str(ports[0]["published"]) == env[setting]
            and f"{ports[0]['target']}/{ports[0]['protocol']}" == expected,
            "PORT_CHANGED",
        )


def _volumes(project: str) -> dict[str, dict[str, Any]]:
    scope = "label=com.docker.compose.project=" + project
    names = docker("volume", "ls", "-q", "--filter", "name=^" + project + "_").splitlines()
    owned = docker("volume", "ls", "-q", "--filter", scope).splitlines()
    require(set(names) == set(owned), "FOREIGN_VOLUME")
    fields = {
        "name": ".Name",
        "created": ".CreatedAt",
        "source": ".Mountpoint",
        "driver": ".Driver",
        "options": ".Options",
        "role": '(index .Labels "com.docker.compose.volume")',
    }
    result = {}
    for volume in _inspect("volume", names, fields):
        role = volume["role"]
        require(
            role in {name for name, _ in VOLUMES.values()}
            and volume["name"] == project + "_" + role
            and volume["driver"] == "local"
            and not volume["options"]
            and volume["created"]
            and volume["source"],
            "FOREIGN_VOLUME",
        )
        result[role] = volume
    return result


def _network(project: str, ids: list[str]) -> str | None:
    name = project + "_default"
    networks = docker("network", "ls", "-q", "--filter", "name=^" + name + "$").splitlines()
    if not networks:
        require(not ids, "NETWORK_MISSING")
        return None
    fields = {
        "id": ".Id",
        "driver": ".Driver",
        "project": '(index .Labels "com.docker.compose.project")',
        "role": '(index .Labels "com.docker.compose.network")',
        "attached": ".Containers",
        "ipam": ".IPAM.Config",
    }
    (network,) = _inspect("network", [name], fields)
    require(
        network["project"] == project
        and network["role"] == "default"
        and network["driver"] == "bridge"
        and set(network["attached"] or {}) <= set(ids),
        "FOREIGN_NETWORK",
    )
    if subnet := os.environ.get("DEV_MC_CLOUD_SUBNET"):
        require([row["Subnet"] for row in network["ipam"]] == [subnet], "SUBNET_CHANGED")
    return str(network["id"])


def _check_mounts(
    service: str, mounts: list[dict[str, Any]], volumes: dict[str, dict[str, Any]], folder: Path
) -> None:
    if service in VOLUMES:
        volume, destination = VOLUMES[service]
        require(len(mounts) == 1 and volume in volumes, "MOUNT_CHANGED")
        mount = mounts[0]
        require(
            mount["Type"] == "volume"
            and mount["Destination"] == destination
            and mount["Name"] == volumes[volume]["name"]
            and mount["Source"] == volumes[volume]["source"]
            and mount["RW"] is True,
            "MOUNT_CHANGED",
        )
        return
    expected = (
        {"/etc/temporal/config/dynamicconfig": folder.parent / "temporal/dynamicconfig"}
        if service == "temporal"
        else {
            "/run/secrets/" + name: folder / name
            for name in ("exit-authority.pem", "secrets-key.json", "exit-fixture")
        }
    )
    require(len(mounts) == len(expected), "MOUNT_CHANGED")
    for mount in mounts:
        source = Path(mount["Source"])
        require(
            mount["Type"] == "bind"
            and mount["RW"] is False
            and source == expected.get(mount["Destination"])
            and source.resolve() == source
            and source.exists(),
            "MOUNT_CHANGED",
        )


def _check_ports(row: dict[str, Any], env: dict[str, str]) -> None:
    expected = {}
    if row["service"] in PORTS:
        port, setting = PORTS[row["service"]]
        expected[port] = [{"HostIp": "127.0.0.1", "HostPort": env[setting]}]
    require(row["publishAll"] is False and (row["bindings"] or {}) == expected, "PORT_CHANGED")
    published = {key: value for key, value in (row["ports"] or {}).items() if value}
    if row["running"] or published:
        require(published == expected, "PORT_CHANGED")


CONTAINER_FIELDS = {
    "id": ".Id",
    "imageId": ".Image",
    "image": ".Config.Image",
    "service": '(index .Config.Labels "com.docker.compose.service")',
    "folder": '(index .Config.Labels "com.docker.compose.project.working_dir")',
    "restart": ".HostConfig.RestartPolicy.Name",
    "network": ".HostConfig.NetworkMode",
    "publishAll": ".HostConfig.PublishAllPorts",
    "bindings": ".HostConfig.PortBindings",
    "ports": ".NetworkSettings.Ports",
    "running": ".State.Running",
    "mounts": ".Mounts",
}


def inspect_resources(project: str, env: dict[str, str], folder: Path) -> dict[str, Any]:
    """Return stable, non-secret identities for the complete or partially created project."""
    scope = "label=com.docker.compose.project=" + project
    ids = docker("ps", "-aq", "--no-trunc", "--filter", scope).splitlines()
    exit_id = docker("ps", "-aq", "--no-trunc", "--filter", "name=^/mc-exit-" + project[-8:] + "$")
    require(not exit_id or exit_id in ids, "FOREIGN_EXIT")
    volumes = _volumes(project)
    network = _network(project, ids)
    images = {**IMAGES, "exit": "mission-control-exit:" + project}
    services = {}
    for row in _inspect("container", ids, CONTAINER_FIELDS):
        service = row["service"]
        require(
            service in SERVICES
            and service not in services
            and Path(row["folder"]).resolve() == folder.parent
            and row["network"] == project + "_default"
            and row["restart"] == "no"
            and row["image"] == images[service]
            and re.fullmatch("sha256:[0-9a-f]{64}", row["imageId"])
            and (service != "exit" or exit_id == row["id"]),
            "FOREIGN_CONTAINER",
        )
        _check_mounts(service, row["mounts"], volumes, folder)
        _check_ports(row, env)
        services[service] = {"id": row["id"], "imageId": row["imageId"]}
    return {"services": services, "volumes": volumes, "network": network}


def check_continuity(prior: dict[str, Any], current: dict[str, Any]) -> None:
    """Allow only additions while completing a recorded partial installation."""
    for kind in ("services", "volumes"):
        for name, identity in prior[kind].items():
            require(current[kind].get(name) == identity, "RESOURCE_CHANGED")
    require(not prior["network"] or current["network"] == prior["network"], "NETWORK_CHANGED")
