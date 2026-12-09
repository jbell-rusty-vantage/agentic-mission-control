"""The case sets of 10's section 18.6 on `docker`, against the machine's real Docker Engine.

Run: `uv run python tests/conformance/sandbox/docker_cells.py`. Each case set that passes writes
`src/mission_control/domain/sandbox/table_data/evidence/docker/<cell>.json`; a cell becomes
`qualified` in `docker.yaml` only with that file. Every sandbox and build it makes is removed.
"""

from __future__ import annotations

import asyncio
import io
import json
import os
import sys
import tarfile
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path

from mission_control.adapters.sandbox.docker_cli import DockerCli
from mission_control.adapters.sandbox.docker_sandbox import DockerSandbox, prepared_tag
from mission_control.application.ports.sandbox_provisioner_port import RecipeFailed
from mission_control.domain.engine.canonical_json import hash_canonical
from mission_control.domain.sandbox.sandbox_rules import (
    Recipe,
    SandboxRef,
    SandboxSpec,
    recipe_hash,
    sandbox_id,
)
from mission_control.domain.surface.edge_types import TenantId

ROOT = Path(__file__).resolve().parents[3]
EVIDENCE = ROOT / "src/mission_control/domain/sandbox/table_data/evidence/docker"
TENANT = TenantId(uuid.UUID("00000000-0000-4000-8000-00000000c0f1"))
# A light recipe of the conformance cases alone: the base image the cells were first qualified on
# (sh, python3, tar, timeout, mkdir, chown), so a case builds in seconds.
BASE = Recipe(
    "ghcr.io/astral-sh/uv:python3.15-trixie-slim"
    "@sha256:5adee0041109ab30b5afbcef1c48d0b6a833365289434e95a404668d4d0a60ff",
)
WITH_JQ = Recipe(
    BASE.image,
    (
        "apt-get update -qq && apt-get install -y -qq --no-install-recommends jq >/dev/null",
        "mkdir -p /workspace/notes && echo prepared > /workspace/notes/built.txt",
    ),
)

Case = Callable[[DockerSandbox], Awaitable[dict[str, object]]]


def spec(name: str, recipe: Recipe, size: str = "small") -> SandboxSpec:
    ref = SandboxRef("docker", sandbox_id(TENANT, name, "conformance", 0))
    return SandboxSpec(ref, TENANT, recipe, recipe_hash(recipe), size, "locked", (), (), ())  # type: ignore[arg-type]


async def started(
    box: DockerSandbox, name: str, recipe: Recipe, size: str = "small"
) -> SandboxSpec:
    s = spec(name, recipe, size)
    tag = await box.prepared(TENANT, s.recipe_hash) or await box.prepare(
        TENANT, recipe, s.recipe_hash, "conformance"
    )
    await box.release(TENANT, s.ref)
    await box.start(s, tag, None)
    return s


async def build_from_recipe(box: DockerSandbox) -> dict[str, object]:
    s = await started(box, "build", WITH_JQ)
    try:
        h = box.handle(TENANT, s.ref)
        jq = h.run("echo '{\"a\": 41}' | jq '.a + 1'", timeout=30)
        built = h.run("cat /workspace/notes/built.txt && id -u && pwd", timeout=30)
        assert jq.exit_code == 0 and jq.output.strip() == "42", jq
        assert built.output.split() == ["prepared", "10001", "/workspace"], built
        again = await box.prepared(TENANT, s.recipe_hash)
        assert again == prepared_tag(TENANT, s.recipe_hash)
        failed = Recipe(BASE.image, ("true", "exit 7"))
        try:
            await box.prepare(TENANT, failed, recipe_hash(failed), "conformance")
            raise AssertionError("a failing setup command built")
        except RecipeFailed as error:
            index = error.index
        assert index == 1, index
        return {"jq": jq.output.strip(), "user": "10001", "prepared_again": True}
    finally:
        await box.release(TENANT, s.ref)


async def files_in_out(box: DockerSandbox) -> dict[str, object]:
    s = await started(box, "files", BASE)
    try:
        h = box.handle(TENANT, s.ref)
        blob = bytes(range(256)) * 4
        errors = h.put_files(
            [("/inputs/a/data.json", b'{"x": 1}'), ("/workspace/bin.dat", blob), ("/etc/x", b"no")]
        )
        assert list(errors) == [None, None, "permission_denied"], errors
        out = h.get_files(
            ["/inputs/a/data.json", "/workspace/bin.dat", "/workspace/none", "/inputs"]
        )
        assert out[0].content == b'{"x": 1}' and out[1].content == blob
        assert out[2].error == "file_not_found" and out[3].error == "is_directory"
        return {"binary_bytes": len(blob), "refused": "permission_denied"}
    finally:
        await box.release(TENANT, s.ref)


async def named_sizes(box: DockerSandbox) -> dict[str, object]:
    s = await started(box, "sizes", BASE, "small")
    try:
        ran = await box.cli.check(
            ["inspect", "-f", "{{.HostConfig.Memory}} {{.HostConfig.NanoCpus}}", s.ref.id]
        )
        assert ran.text == f"{2 * 1024**3} 1000000000", ran.text
        return {"small": ran.text}
    finally:
        await box.release(TENANT, s.ref)


async def locked_network(box: DockerSandbox) -> dict[str, object]:
    s = await started(box, "locked", BASE)
    try:
        h = box.handle(TENANT, s.ref)
        probe = h.run(
            "python3 -c \"import socket; socket.create_connection(('1.1.1.1', 443), 3)\"",
            timeout=30,
        )
        links = h.run("ls /sys/class/net", timeout=30)
        mode = await box.cli.check(["inspect", "-f", "{{.HostConfig.NetworkMode}}", s.ref.id])
        caps = await box.cli.check(["inspect", "-f", "{{.HostConfig.CapDrop}}", s.ref.id])
        assert probe.exit_code != 0, probe
        assert links.output.split() == ["lo"], links
        assert mode.text == "none" and "ALL" in caps.text
        nets = await box.cli.check(["network", "ls", "--format", "{{.Name}}"])
        assert f"mc-net-{s.ref.id}" not in nets.text
        return {"interfaces": links.output.split(), "network_mode": mode.text}
    finally:
        await box.release(TENANT, s.ref)


async def snapshot_restore(box: DockerSandbox) -> dict[str, object]:
    s = await started(box, "snap", BASE)
    t = spec("snap-target", BASE)
    try:
        h = box.handle(TENANT, s.ref)
        h.run(
            "mkdir -p d && echo one > d/a.txt && ln -s d/a.txt link && ln -s /etc/passwd out",
            timeout=30,
        )
        archive = await box.archive(TENANT, s.ref, 1 << 30)
        with tarfile.open(fileobj=io.BytesIO(archive)) as packed:
            names = packed.getnames()
        assert "out" not in names and "d/a.txt" in names and "link" in names, names
        await box.start(t, prepared_tag(TENANT, t.recipe_hash), None)
        await box.unpack(TENANT, t.ref, archive)
        back = box.handle(TENANT, t.ref).run("cat link", timeout=30)
        assert back.output.strip() == "one", back
        return {"members": sorted(names), "bytes": len(archive)}
    finally:
        await box.release(TENANT, s.ref)
        await box.release(TENANT, t.ref)


async def stop_resume(box: DockerSandbox) -> dict[str, object]:
    s = await started(box, "stop", BASE)
    try:
        box.handle(TENANT, s.ref).run("echo kept > k.txt", timeout=30)
        await box.stop(TENANT, s.ref)
        assert await box.find(TENANT, s.ref) == "stopped"
        await box.resume(TENANT, s.ref)
        assert await box.find(TENANT, s.ref) == "running"
        kept = box.handle(TENANT, s.ref).run("cat k.txt", timeout=30)
        assert kept.output.strip() == "kept"
        return {"kept": True}
    finally:
        await box.release(TENANT, s.ref)
        assert await box.find(TENANT, s.ref) is None


CASES: dict[str, Case] = {
    "build_from_recipe": build_from_recipe,
    "files_in_out": files_in_out,
    "named_sizes": named_sizes,
    "locked_network": locked_network,
    "snapshot_restore": snapshot_restore,
    "stop_resume": stop_resume,
}


async def main(names: list[str]) -> int:
    box = DockerSandbox(DockerCli(os.environ))
    version = (await box.cli.check(["version", "-f", "{{.Server.Version}}"])).text
    failed = 0
    for name in names or list(CASES):
        try:
            observed = await CASES[name](box)
            outcome = "passed"
        except Exception as error:
            observed, outcome = {"error": repr(error)[:500]}, "failed"
            failed += 1
        print(name, outcome, json.dumps(observed)[:300])
        if outcome == "passed":
            EVIDENCE.mkdir(parents=True, exist_ok=True)
            (EVIDENCE / f"{name}.json").write_text(
                json.dumps(
                    {
                        "case_set": f"tests/conformance/sandbox/docker_cells.py::{name}",
                        "sandbox_provider": "docker",
                        "engine": version,
                        "cell": name,
                        "outcome": outcome,
                        "input_hash": hash_canonical(name),
                        "observations": observed,
                        "ran_at": datetime.now(UTC).isoformat(),
                    },
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
                newline="\n",
            )
    left = await box.cli.check(["ps", "-a", "--filter", f"label=mc.tenant={TENANT}", "-q"])
    assert not left.text, left.text
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1:])))
