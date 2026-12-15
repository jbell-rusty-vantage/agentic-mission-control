"""Defect: a partial lab startup adopts changed containers, mounts, hosts or images on retry."""

import json
from copy import deepcopy
from unittest.mock import Mock

import pytest
from tools.dev import cloud_resources as resources
from tools.dev import cloud_stack
from tools.dev.cloud_resources import CloudRefused


def test_compose_must_be_private_before_up(project):
    services = {key: {"image": image, "restart": "no"} for key, image in resources.IMAGES.items()}
    services["exit"] = {"image": "mission-control-exit:" + project.project, "restart": "no"}
    env = {}
    for name, (target, setting) in resources.PORTS.items():
        env[setting] = "19000"
        services[name]["ports"] = [
            {
                "host_ip": "127.0.0.1",
                "published": env[setting],
                "target": int(target.split("/")[0]),
                "protocol": "tcp",
            }
        ]
    resources.check_services(project.project, env, services)
    for mismatch in (
        {"restart": "unless-stopped"},
        {"privileged": True},
        {"image": "other"},
        {"ports": []},
        {"ports": [{"host_ip": "0.0.0.0"}]},
    ):
        changed = deepcopy(services)
        changed["postgres"].update(mismatch)
        with pytest.raises(CloudRefused):
            resources.check_services(project.project, env, changed)


@pytest.fixture
def project(tmp_path, monkeypatch):
    folder = tmp_path / ".generated"
    folder.mkdir()
    (folder / "local.env").write_text("# synthetic", encoding="ascii")
    monkeypatch.setattr(cloud_stack, "FOLDER", folder)
    lab = object.__new__(cloud_stack.CloudStack)
    lab.folder = folder
    lab.project = "mc-disposable-example"
    lab.env = {"MC_LOCAL_POSTGRES_PORT": "55432"}
    lab.record = tmp_path / "claim.json"
    lab.claim = {"resources": {"services": {}, "volumes": {}, "network": None}}
    return lab


@pytest.fixture
def observed(project, monkeypatch):
    target = project.project + "_postgres-data"
    volume = {
        "role": "postgres-data",
        "driver": "local",
        "name": target,
        "created": "first",
        "source": "/lab/" + target,
        "options": None,
    }
    network = {
        "id": "network",
        "role": "default",
        "driver": "bridge",
        "project": project.project,
        "attached": {"owned": {}},
    }
    published = {"5432/tcp": [{"HostIp": "127.0.0.1", "HostPort": "55432"}]}
    container = {
        "id": "owned",
        "service": "postgres",
        "image": "postgres:16",
        "imageId": "sha256:" + "a" * 64,
        "restart": "no",
        "network": project.project + "_default",
        "folder": str(project.folder.parent),
        "bindings": deepcopy(published),
        "ports": published,
        "publishAll": False,
        "running": True,
        "mounts": [
            {
                "Type": "volume",
                "Name": target,
                "Source": volume["source"],
                "Destination": "/var/lib/postgresql/data",
                "RW": True,
            }
        ],
    }
    data = {"container": container, "network": network, "volume": volume}

    def docker(kind, *args):
        if kind == "ps":
            return "" if args[-1].startswith("name=") else "owned"
        if args[0] == "ls":
            return target if kind == "volume" else "network"
        assert args[:2] == ("inspect", "--format") and ".Config.Env" not in args[2]
        return json.dumps(data[kind])

    monkeypatch.setattr(resources, "docker", docker)
    project.claim["resources"] = resources.inspect_resources(
        project.project, project.env, project.folder
    )
    return data


@pytest.mark.parametrize(
    "value", ["8.8.8.0/27", "127.0.0.0/27", "10.0.0.4/27", "10.0.0.0/28", "::/27", None]
)
def test_only_aligned_private_task_networks_are_accepted(value):
    with pytest.raises(CloudRefused, match="SUBNET_INVALID"):
        cloud_stack._cloud_subnet(value)


def test_the_actual_network_must_match_the_second_half(project, observed, monkeypatch):
    subnet = cloud_stack._cloud_subnet("10.42.21.32/27")
    assert subnet == "10.42.21.48/28"
    monkeypatch.setenv("DEV_MC_CLOUD_SUBNET", subnet)
    observed["network"]["ipam"] = [{"Subnet": subnet}]
    project._guard_resources()
    observed["network"]["ipam"] = [{"Subnet": "10.42.21.32/28"}]
    with pytest.raises(CloudRefused, match="SUBNET_CHANGED"):
        project._guard_resources()


@pytest.mark.parametrize(
    ("kind", "key", "value"),
    [
        ("container", "image", "postgres:17"),
        ("container", "imageId", "sha256:" + "b" * 64),
        ("container", "restart", "unless-stopped"),
        ("container", "service", "other"),
        ("container", "id", "changed"),
        ("container", "bindings", {}),
        ("container", "publishAll", True),
        ("container", "ports", {"5432/tcp": [{"HostIp": "0.0.0.0", "HostPort": "55432"}]}),
        ("container", "mounts", []),
        ("volume", "source", "/foreign"),
        ("volume", "created", "second"),
        ("volume", "options", {"device": "/foreign"}),
        ("network", "id", "changed"),
        ("network", "attached", {"other": {}}),
    ],
)
def test_changed_resource_is_refused_before_restart(project, observed, kind, key, value):
    project._guard_resources()
    observed[kind][key] = value
    with pytest.raises(CloudRefused):
        project._guard_resources()


def test_read_only_mount_cannot_change_location_or_mode(project):
    target = project.folder.parent / "temporal/dynamicconfig"
    target.mkdir(parents=True)
    mount = {
        "Type": "bind",
        "Destination": "/etc/temporal/config/dynamicconfig",
        "Source": str(target),
        "RW": False,
    }
    resources._check_mounts("temporal", [mount], {}, project.folder)
    for changed in ({"RW": True}, {"Source": str(project.folder)}):
        with pytest.raises(CloudRefused, match="MOUNT_CHANGED"):
            resources._check_mounts("temporal", [{**mount, **changed}], {}, project.folder)


def test_recover_partial_without_recreating_resources(project, monkeypatch):
    partial = {
        "services": {"postgres": {"id": "owned"}},
        "volumes": {"postgres-data": {"created": "first"}},
        "network": "network",
    }
    complete = {
        "services": {name: {"id": "owned"} for name in resources.SERVICES},
        "volumes": {name: {"created": "first"} for name, _ in resources.VOLUMES.values()},
        "network": "network",
    }
    inspect = Mock(side_effect=[partial, partial, complete])
    monkeypatch.setattr(cloud_stack, "inspect_resources", inspect)
    install = Mock(side_effect=[cloud_stack.stack.StackError("interrupted"), 0])
    monkeypatch.setattr(cloud_stack.stack, "up", install)
    with pytest.raises(cloud_stack.stack.StackError):
        project._install()
    project.claim = json.loads(project.record.read_bytes())
    assert "prepared" not in project.claim and project.claim["resources"] == partial
    project._guard_resources()
    project._install()
    assert project.claim["prepared"] and project.claim["resources"] == complete
    for call in install.call_args_list:
        assert call.args == (False, cloud_stack.SEED, "stack") and call.kwargs["preserve"]
        assert call.kwargs["detached"]
    complete["services"]["postgres"]["id"] = "replacement"
    with pytest.raises(CloudRefused, match="RESOURCE_CHANGED"):
        resources.check_continuity(partial, complete)


def test_down_is_repeatable_and_never_removes_resources(project, observed, monkeypatch):
    observed["container"].update(running=False, ports={})
    compose = Mock(return_value=Mock(stdout=""))
    monkeypatch.setattr(cloud_stack.stack, "compose", compose)
    for name in ("refuse_another_claim", "stop_process", "give_back_claim"):
        monkeypatch.setattr(cloud_stack.stack, name, Mock())
    project.stop()
    project.stop()
    assert [call.args for call in compose.call_args_list] == [
        ("stop",),
        ("ps", "--status", "running", "--services"),
    ] * 2
