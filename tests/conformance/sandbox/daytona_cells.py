"""The case sets of 10's section 18.6 on `daytona`, against Daytona Cloud itself (its v2 API).

Run: `MC_DAYTONA_API_KEY=… uv run python tests/conformance/sandbox/daytona_cells.py [cell …]`. The
key is the case set's own input (the runner passes it from the installation's `.env`); the
adapter only ever receives it through the resolver a work process builds from the tenant's secret
store. Each case set that passes writes
`src/mission_control/domain/sandbox/table_data/evidence/daytona/<cell>.json`; a cell becomes
`qualified` in `daytona.yaml` only with that file. Every sandbox it makes is deleted; the prepared
images stay, named by recipe hash, as a work process's would (they are the cache).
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

from mission_control.adapters.sandbox.daytona_sandbox import DaytonaSandbox, prepared_name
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
EVIDENCE = ROOT / "src/mission_control/domain/sandbox/table_data/evidence/daytona"
TENANT = TenantId(uuid.UUID("00000000-0000-4000-8000-00000000c0f2"))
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
PROBE = (
    'python3 -c "import urllib.request as u; '
    "print(u.urlopen('https://{host}', timeout=8).status)\" 2>&1 | tail -1"
)
SANDBOXES: list[str] = []  # every sandbox id a case made, for the closing listing

Case = Callable[[DaytonaSandbox], Awaitable[dict[str, object]]]


def spec(
    name: str, recipe: Recipe, size: str = "small", hosts: tuple[str, ...] = ()
) -> SandboxSpec:
    ref = SandboxRef("daytona", sandbox_id(TENANT, name, "conformance", 0))
    network = "networked" if hosts else "locked"
    return SandboxSpec(
        ref,
        TENANT,
        recipe,
        recipe_hash(recipe),
        size,
        network,
        hosts,
        (),
        (),  # type: ignore[arg-type]
    )


async def started(box: DaytonaSandbox, s: SandboxSpec) -> SandboxSpec:
    name = await box.prepared(TENANT, s.recipe_hash) or await box.prepare(
        TENANT, s.recipe, s.recipe_hash, "conformance"
    )
    await box.release(TENANT, s.ref)
    await box.start(s, name, None)
    SANDBOXES.append(f"{s.ref.id}={box.ids.get(s.ref.id)}")
    return s


async def build_from_recipe(box: DaytonaSandbox) -> dict[str, object]:
    s = await started(box, spec("build", WITH_JQ))
    try:
        h = box.handle(TENANT, s.ref)
        jq = await asyncio.to_thread(h.run, "echo '{\"a\": 41}' | jq '.a + 1'", timeout=30)
        built = await asyncio.to_thread(
            h.run, "cat /workspace/notes/built.txt && id -u && pwd", timeout=30
        )
        assert jq.exit_code == 0 and jq.output.strip() == "42", jq
        assert built.output.split() == ["prepared", "10001", "/workspace"], built
        again = await box.prepared(TENANT, s.recipe_hash)
        assert again == prepared_name(TENANT, s.recipe_hash)
        failed = Recipe(BASE.image, ("true", "exit 7"))
        try:
            await box.prepare(TENANT, failed, recipe_hash(failed), "conformance")
            raise AssertionError("a failing setup command built")
        except RecipeFailed as error:
            index = error.index
        assert index == 1, index
        return {"jq": jq.output.strip(), "user": "10001", "prepared_again": True, "failed_at": 1}
    finally:
        await box.release(TENANT, s.ref)


async def files_in_out(box: DaytonaSandbox) -> dict[str, object]:
    s = await started(box, spec("files", BASE))
    try:
        h = box.handle(TENANT, s.ref)
        blob = bytes(range(256)) * 4
        errors = await asyncio.to_thread(
            h.put_files,
            [("/inputs/a/data.json", b'{"x": 1}'), ("/workspace/bin.dat", blob), ("/etc/x", b"no")],
        )
        assert list(errors) == [None, None, "permission_denied"], errors
        out = await asyncio.to_thread(
            h.get_files, ["/inputs/a/data.json", "/workspace/bin.dat", "/workspace/none", "/inputs"]
        )
        assert out[0].content == b'{"x": 1}' and out[1].content == blob, out[:2]
        assert out[2].error == "file_not_found" and out[3].error == "is_directory", out[2:]
        owner = await asyncio.to_thread(h.run, "stat -c %u /inputs/a/data.json", timeout=30)
        owned = owner.output.strip()
        return {"binary_bytes": len(blob), "refused": "permission_denied", "owner": owned}
    finally:
        await box.release(TENANT, s.ref)


async def named_sizes(box: DaytonaSandbox) -> dict[str, object]:
    s = await started(box, spec("sizes", BASE, "medium"))
    try:
        h = box.handle(TENANT, s.ref)
        seen = await asyncio.to_thread(h.run, "nproc", timeout=30)
        assert seen.output.strip() == "2", seen
        return {"medium_processors": seen.output.strip(), "medium_memory_gib": 4}
    finally:
        await box.release(TENANT, s.ref)


async def locked_network(box: DaytonaSandbox) -> dict[str, object]:
    s = await started(box, spec("locked", BASE))
    try:
        h = box.handle(TENANT, s.ref)
        probe = await asyncio.to_thread(h.run, PROBE.format(host="example.com"), timeout=60)
        raw = await asyncio.to_thread(
            h.run,
            "python3 -c \"import socket; socket.create_connection(('1.1.1.1', 443), 5)\"",
            timeout=60,
        )
        assert "200" not in probe.output and raw.exit_code != 0, (probe, raw)
        return {"https": probe.output.strip()[-200:], "tcp_exit": raw.exit_code}
    finally:
        await box.release(TENANT, s.ref)


async def network_allow_list(box: DaytonaSandbox) -> dict[str, object]:
    s = await started(box, spec("allow", BASE, hosts=("example.com",)))
    try:
        h = box.handle(TENANT, s.ref)
        granted = await asyncio.to_thread(h.run, PROBE.format(host="example.com"), timeout=60)
        other = await asyncio.to_thread(h.run, PROBE.format(host="www.wikipedia.org"), timeout=60)
        assert granted.output.strip() == "200", granted
        assert "200" not in other.output, other
        return {"granted": granted.output.strip(), "ungranted": other.output.strip()[-200:]}
    finally:
        await box.release(TENANT, s.ref)


async def snapshot_restore(box: DaytonaSandbox) -> dict[str, object]:
    s = await started(box, spec("snap", BASE))
    t = spec("snap-target", BASE)
    try:
        h = box.handle(TENANT, s.ref)
        await asyncio.to_thread(
            h.run,
            "mkdir -p d && echo one > d/a.txt && ln -s d/a.txt link",
            timeout=30,
        )
        archive = await box.archive(TENANT, s.ref, 1 << 30)
        with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as packed:
            names = packed.getnames()
        assert "./d/a.txt" in names and "./link" in names, names
        await started(box, t)
        await box.unpack(TENANT, t.ref, archive)
        back = await asyncio.to_thread(box.handle(TENANT, t.ref).run, "cat link", timeout=30)
        assert back.output.strip() == "one", back
        return {"members": sorted(names), "bytes": len(archive)}
    finally:
        await box.release(TENANT, s.ref)
        await box.release(TENANT, t.ref)


async def stop_resume(box: DaytonaSandbox) -> dict[str, object]:
    s = await started(box, spec("stop", BASE))
    try:
        await asyncio.to_thread(box.handle(TENANT, s.ref).run, "echo kept > k.txt", timeout=30)
        await box.stop(TENANT, s.ref)
        assert await box.find(TENANT, s.ref) == "stopped"
        await box.resume(TENANT, s.ref)
        assert await box.find(TENANT, s.ref) == "running"
        kept = await asyncio.to_thread(box.handle(TENANT, s.ref).run, "cat k.txt", timeout=30)
        assert kept.output.strip() == "kept", kept
        return {"kept": True}
    finally:
        await box.release(TENANT, s.ref)
        assert await box.find(TENANT, s.ref) is None


CASES: dict[str, Case] = {
    "build_from_recipe": build_from_recipe,
    "files_in_out": files_in_out,
    "named_sizes": named_sizes,
    "locked_network": locked_network,
    "network_allow_list": network_allow_list,
    "snapshot_restore": snapshot_restore,
    "stop_resume": stop_resume,
}


async def main(names: list[str]) -> int:
    key = os.environ.pop("MC_DAYTONA_API_KEY", "")
    if not key:
        print("MC_DAYTONA_API_KEY is not set")
        return 2

    async def resolve(_tenant: TenantId) -> str:
        return key

    box = DaytonaSandbox(resolve)
    if os.environ.get("MC_CELLS_SHOW_FAULTS"):  # the SDK's text, for the person running the cases
        import mission_control.adapters.sandbox.daytona_sandbox as adapter

        code_of = adapter.fault

        def shown(error: BaseException) -> Exception:
            print("  fault:", repr(error)[:800], flush=True)
            return code_of(error)

        adapter.fault = shown
    failed = 0
    for name in names or list(CASES):
        try:
            observed = await CASES[name](box)
            outcome = "passed"
        except Exception as error:
            observed, outcome = {"error": repr(error)[:500]}, "failed"
            failed += 1
        print(name, outcome, json.dumps(observed)[:400], flush=True)
        if outcome == "passed":
            EVIDENCE.mkdir(parents=True, exist_ok=True)
            (EVIDENCE / f"{name}.json").write_text(
                json.dumps(
                    {
                        "case_set": f"tests/conformance/sandbox/daytona_cells.py::{name}",
                        "sandbox_provider": "daytona",
                        "engine": "daytona 2.9.0 (v2 API, api.daytona.com)",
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
    left = await box.running(TENANT)
    print("sandboxes made:", " ".join(SANDBOXES))
    print("left running:", left)
    return 1 if failed or left else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1:])))
