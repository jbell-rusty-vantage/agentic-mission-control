"""Real F0 worker crashes at the four scripted observation points of 06 §9.8."""

import asyncio
import base64
import hashlib
import json
import shutil
import time
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml
from tests.acceptance.engine_walk import configured, fixture_agent, launch, wait_for_end
from tests.acceptance.launch_walk import MANIFESTS, LaunchWalk
from tests.acceptance.process_crash import kill_worker
from tests.acceptance.test_01_architecture import missionctl, run_dev
from tests.acceptance.test_03_manifest_and_compiler import FIXTURES, PROVIDERS
from tests.acceptance.test_04_launch import database

SCAN = "scan/attempt:1/session:1"
HOLDS = {
    "ac-2": {"name": "replied", "at": "after_model"},
    "ac-3": {"name": "answered", "at": "after_tool", "tool": "submit_output"},
    "record-ac-3": {"name": "tool_open", "at": "before_tool", "tool": "submit_output"},
    "log-completeness": {"name": "ended", "at": "after_run"},
}


def _fixture(folder, case):
    seed = folder / "seed"
    shutil.copytree(FIXTURES / "seed_f0", seed)
    path = seed / "model" / f"{case}@1.yaml"
    item = yaml.safe_load((seed / "model/default@1.yaml").read_bytes())
    item["ref"] = f"model:{case}@1"
    item["body"]["scripts"]["scan"]["replies"][0]["hold"] = HOLDS[case]
    path.write_text(yaml.safe_dump(item), encoding="utf-8")
    manifest = yaml.safe_load((MANIFESTS / "f0.yaml").read_bytes())
    manifest["workflow"]["environment"]["model"] = item["ref"]
    manifest_path = folder / "f0.yaml"
    manifest_path.write_text(yaml.safe_dump(manifest), encoding="utf-8")
    return seed, manifest_path


def _cli(operation, fields):
    args = [operation, "--json"]
    for name, value in fields.items():
        args.extend(["--" + name.replace("_", "-"), str(value)])
    done = missionctl(*args)
    assert done.returncode == 0, done.stdout + done.stderr
    return json.loads(done.stdout)["reply"]


def _entries(walk, run, address, *, cli=False):
    fields = {"run_id": run, "address": address, "limit": 100, "budget": 32000}
    rows = []
    while True:
        page = (
            _cli("list_entries", fields)
            if cli
            else walk.reply(walk.request("list_entries", fields))
        )
        rows.extend(page["entries"])
        if page["next"] is None:
            break
        assert page["next"] > fields.get("after", 0)
        fields["after"] = page["next"]
    assert len({row["position"] for row in rows}) == len(rows)
    assert len({(r["address"].rsplit("/", 1)[0], r["key"]) for r in rows}) == len(rows)
    return rows


def _wait_reached(path):
    until = time.monotonic() + 120
    while not path.exists():
        assert time.monotonic() < until, f"Script did not reach {path.name}"
        time.sleep(0.2)


def _wait_open(walk, run, kind):
    until = time.monotonic() + 5
    while True:
        rows = _entries(walk, run, SCAN)
        for row in rows:
            if row["kind"] == kind and row["state"] == "open":
                return row
        assert time.monotonic() < until, f"No open {kind}: {rows}"
        time.sleep(0.25)


def _read_output(run, row):
    fields = {"run_id": run, "address": row["address"]}
    output = bytearray()
    while True:
        page = _cli("open", fields)
        output.extend(
            page["text"].encode() if page["text"] is not None else base64.b64decode(page["base64"])
        )
        if page["next"] is None:
            break
        fields["offset"] = page["next"]
    assert "sha256:" + hashlib.sha256(output).hexdigest() == row["body"]["hash"] == page["hash"]
    assert json.loads(output) == {"sdks": [{"name": "x", "version": "1"}], "sdk_count": 1}


def crash_walk(case, *, proofs=None):
    from tests.conformance.deep_agents.crash_cells import snapshot, verify_crash
    from tests.conformance.deep_agents.crash_observation import observe_worker

    hold = HOLDS[case]["name"]
    with TemporaryDirectory() as directory:
        folder = Path(directory)
        seed, manifest = _fixture(folder, case)
        release, reached = folder / (hold + ".release"), folder / (hold + ".reached")
        with (
            observe_worker(folder) if proofs is not None else nullcontext(),
            configured(seed, folder),
        ):
            walk = LaunchWalk(manifest, {"topic": "agent SDKs"}, fixture_agent())
            seal = launch(walk)
            run = seal["run_id"]
            try:
                _wait_reached(reached)
                before = None
                if case in ("ac-2", "record-ac-3"):
                    before = _wait_open(walk, run, "model_call" if case == "ac-2" else "tool_call")
                if case == "ac-3":
                    assert (
                        sum(r["kind"] == "output_submitted" for r in _entries(walk, run, SCAN)) == 1
                    )
                saved = asyncio.run(snapshot(walk.env, run)) if proofs is not None else None
                kill_worker("work", walk.env)
                with database(walk.env) as conn:
                    (at_kill,) = conn.execute("SELECT clock_timestamp()").fetchone()
                if case == "record-ac-3":
                    reached.unlink()
                else:
                    release.touch()
                restarted = run_dev(
                    "restart",
                    "work",
                    "--set",
                    f"MC_SEED_DIR={seed}",
                    "--set",
                    f"MC_PROVIDER_TABLE_DIR={PROVIDERS}",
                    "--set",
                    f"MC_HOLD_DIR={folder}",
                )
                assert restarted.returncode == 0, restarted.stderr
                if case == "record-ac-3":
                    _wait_reached(reached)
                    release.touch()
                wait_for_end(walk, seal)
                whole = _entries(walk, run, "", cli=True)
                scan = _entries(walk, run, SCAN, cli=True)
                assert scan == [row for row in whole if row["address"].startswith(SCAN + "/")]
                (submitted,) = [r for r in scan if r["kind"] == "output_submitted"]
                _read_output(run, submitted)
                (model,) = [r for r in scan if r["kind"] == "model_call"]
                (tool,) = [r for r in scan if r["kind"] == "tool_call"]
                assert model["state"] == tool["state"] == "closed"
                if before:
                    final = model if case == "ac-2" else tool
                    assert final["reopened"] == 1
                    assert (final["seq"], final["position"]) == (before["seq"], before["position"])
                    with database(walk.env) as conn:
                        (batch,) = conn.execute(
                            "SELECT reply FROM mission_control.entry_batch "
                            "WHERE run_id=%s AND address=%s AND created_at>%s "
                            "ORDER BY created_at LIMIT 1",
                            (run, SCAN, at_kill),
                        ).fetchone()
                        assert batch["abandoned"] >= 1
                if case == "ac-2":
                    assert model["facts"]["input_tokens"] == 120
                    assert model["facts"]["output_tokens"] == 40
                if proofs is not None:
                    after = asyncio.run(snapshot(walk.env, run))
                    proofs[case] = verify_crash(case, folder, saved, after)
                return run, scan
            finally:
                release.touch()
