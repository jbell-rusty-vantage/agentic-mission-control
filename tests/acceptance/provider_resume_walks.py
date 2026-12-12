"""Real F0 worker crashes at the four scripted observation points of 06 §9.8."""

import asyncio
import base64
import hashlib
import json
import re
import shutil
import time
import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

import yaml
from tests.acceptance.engine_walk import configured, fixture_agent, launch, wait_for_end
from tests.acceptance.launch_walk import MANIFESTS, LaunchWalk
from tests.acceptance.process_crash import kill_worker
from tests.acceptance.provider_walks import PACKAGE
from tests.acceptance.test_01_architecture import missionctl, run_dev
from tests.acceptance.test_03_manifest_and_compiler import FIXTURES, PROVIDERS
from tests.acceptance.test_04_launch import database

from mission_control.adapters.providers.deep_agents.checkpoint_store import thread_id
from mission_control.application.workflow.provider_source import read_provider_table
from mission_control.domain.engine.canonical_json import write_canonical

SCAN = "scan/attempt:1/session:1"
INJECTED_TOOL_CLOSE = "injected-tool-close-loss"
HOLDS = {
    "ac-2": {"name": "replied", "at": "after_model"},
    "ac-3": {"name": "answered", "at": "after_tool", "tool": "submit_output"},
    "record-ac-3": {"name": "tool_open", "at": "before_tool", "tool": "submit_output"},
    "log-completeness": {"name": "ended", "at": "after_run"},
    INJECTED_TOOL_CLOSE: {"name": "ended", "at": "after_run"},
}


def crash_input(case, *, conformance=False):
    model = yaml.safe_load((FIXTURES / "seed_f0/model/default@1.yaml").read_bytes())
    model["ref"] = f"model:{case}@1"
    model["body"]["scripts"]["scan"]["replies"][0]["hold"] = HOLDS[case]
    manifest = yaml.safe_load((MANIFESTS / "f0.yaml").read_bytes())
    manifest["workflow"]["environment"]["model"] = model["ref"]
    if conformance:
        manifest["workflow"]["stages"][0]["inputs"][0]["placement"] = "file"
    return {
        "delay_tool_close": case == INJECTED_TOOL_CLOSE,
        "model": model,
        "manifest": manifest,
        "inputs": {"topic": "agent SDKs"},
        "table_version": read_provider_table(PROVIDERS).version,
    }


def _fixture(folder, case, inputs):
    seed = folder / "seed"
    shutil.copytree(FIXTURES / "seed_f0", seed)
    path = seed / "model" / f"{case}@1.yaml"
    path.write_text(yaml.safe_dump(inputs["model"]), encoding="utf-8")
    manifest = inputs["manifest"]
    manifest_path = folder / "f0.yaml"
    manifest_path.write_text(yaml.safe_dump(manifest), encoding="utf-8")
    return seed, manifest_path


def _cli(operation, fields):
    args = [*operation.split("_"), "--json"]  # `run_entries` is `missionctl run entries`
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
            _cli("run_entries", fields) if cli else walk.reply(walk.request("run_entries", fields))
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


def _read_body(run, row):
    fields = {"run_id": run, "address": row["address"]}
    output = bytearray()
    while True:
        page = _cli("run_entry", fields)
        output.extend(
            page["text"].encode() if page["text"] is not None else base64.b64decode(page["base64"])
        )
        if page["next"] is None:
            break
        fields["offset"] = page["next"]
    assert "sha256:" + hashlib.sha256(output).hexdigest() == row["body"]["hash"] == page["hash"]
    return bytes(output)


def _check_both_sessions(walk, run, model):
    whole = _entries(walk, run, "", cli=True)
    with database(walk.env) as conn:
        stored = conn.execute(
            "SELECT address || '/entry:' || seq, key, position FROM mission_control.entry "
            "WHERE run_id=%s ORDER BY position",
            (run,),
        ).fetchall()
        points = conn.execute(
            "SELECT unit_address, checkpoint_ns, checkpoint_id "
            "FROM mission_control.provider_checkpoint "
            "WHERE run_id=%s AND attempt=1 AND session=1",
            (run,),
        ).fetchall()
    assert [(row["address"], row["key"], row["position"]) for row in whole] == stored
    units = _cli("run_units", {"run_id": run})["units"]
    assert [(u["address"], u["status"], u["settlement"]) for u in units] == [
        ("scan", "accepted", "complete"),
        ("summarize", "accepted", "complete"),
    ]
    pins = tomllib.loads((PACKAGE / "pins.toml").read_text())["pins"]
    outputs = {
        "scan": write_canonical({"sdks": [{"name": "x", "version": "1"}], "sdk_count": 1}),
        "summarize": b"One SDK: x, version 1.",
    }
    sessions = {}
    for stage, output in outputs.items():
        address = f"{stage}/attempt:1/session:1"
        rows = _entries(walk, run, address, cli=True)
        assert rows == [row for row in whole if row["address"].startswith(address + "/")]
        assert [r["kind"] for r in rows[:2]] == ["session_started", "plan_delivered"]
        assert rows[-1]["kind"] == "session_ended" and any(r["kind"] == "model_call" for r in rows)
        seen = [r["facts"]["handle"] for r in rows if r["kind"] == "point"]
        assert seen and {(p["checkpoint_ns"], p["checkpoint_id"]) for p in seen} == {
            (ns, checkpoint) for unit, ns, checkpoint in points if unit == stage
        }
        config = json.loads(_read_body(run, rows[0]))
        assert config["pins"] == pins and config["model"] == model and config["placements"]
        assert all(
            p["part"] and p["where"] and re.fullmatch(r"sha256:[0-9a-f]{64}", p["hash"])
            for p in config["placements"]
        )
        (submitted,) = [r for r in rows if r["kind"] == "output_submitted"]
        assert submitted["facts"] == {
            "name": "sdks" if stage == "scan" else "summary",
            "facts": {"sdk_count": 1} if stage == "scan" else {},
        }
        assert submitted["body"]["size"] == len(output)
        assert submitted["body"]["media_type"] == (
            "application/json" if stage == "scan" else "text/markdown"
        )
        assert _read_body(run, submitted) == output
        sessions[stage] = rows
    assert sum(map(len, sessions.values())) == len(whole)
    return sessions["scan"]


def crash_walk(case, *, conformance=False, proofs=None):
    from tests.conformance.deep_agents.crash_cells import snapshot, verify_crash
    from tests.conformance.deep_agents.crash_observation import observe_worker

    hold = HOLDS[case]["name"]
    with TemporaryDirectory() as directory:
        folder = Path(directory)
        inputs = crash_input(case, conformance=conformance)
        if inputs["delay_tool_close"]:
            (folder / "delay-tool-close").touch()
        seed, manifest = _fixture(folder, case, inputs)
        release, reached = folder / (hold + ".release"), folder / (hold + ".reached")
        with observe_worker(folder), configured(seed, folder):
            walk = LaunchWalk(manifest, inputs["inputs"], fixture_agent())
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
                reply_before = _wait_open(walk, run, "message") if case == "ac-2" else None
                saved = asyncio.run(snapshot(walk.env, run))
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
                    f"MC_HOLD_DIR={folder}",
                )
                assert restarted.returncode == 0, restarted.stderr
                if case == "record-ac-3":
                    _wait_reached(reached)
                    release.touch()
                wait_for_end(walk, seal)
                scan = _check_both_sessions(walk, run, inputs["model"]["ref"])
                (submitted,) = [r for r in scan if r["kind"] == "output_submitted"]
                with database(walk.env) as conn:
                    assert conn.execute(
                        "SELECT count(*) FROM mission_control.blob "
                        "WHERE hash=%s AND state='present'",
                        (submitted["body"]["hash"],),
                    ).fetchone() == (1,)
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
                        (operation,) = batch["ops"]
                        assert operation["outcome"] == "abandoned" and operation["key"] is None
                        assert batch["abandoned"] >= 1
                assert submitted["facts"]["name"] == "sdks"
                if case == "ac-2":
                    identity = f"mc:reply:{thread_id(UUID(run), 'scan', 1, 1)}:1"
                    (reply,) = [r for r in scan if r["facts"].get("message_id") == identity]
                    assert reply["state"] == "closed" and reply["reopened"] == 1
                    assert reply_before["facts"]["message_id"] == identity
                    assert (reply["seq"], reply["position"]) == (
                        reply_before["seq"],
                        reply_before["position"],
                    )
                    assert model["facts"]["input_tokens"] == 120
                    assert model["facts"]["output_tokens"] == 40
                after = asyncio.run(snapshot(walk.env, run))
                observed = verify_crash(case, folder, saved, after)
                if conformance:
                    assert set(saved["files"]) == {"/inputs/topic/topic"}
                    topic = saved["files"]["/inputs/topic/topic"]
                    assert topic["encoding"] == "utf-8" and topic["content"] == "agent SDKs"
                if proofs is not None:
                    proofs[case] = observed
                    print(
                        "Crash proof",
                        json.dumps(
                            {
                                "case": case,
                                "run": run,
                                "checkpoint": saved["checkpoint"],
                                "before_gaps": saved["gap"],
                                "after_gaps": after["gap"],
                                "model": [model["key"], model["reopened"]],
                                "tool": [tool["key"], tool["reopened"]],
                                "output": [submitted["key"], submitted["body"]["hash"]],
                                "replies": [
                                    [r["key"], r["reopened"]]
                                    for r in scan
                                    if r["kind"] == "message" and r["facts"]["role"] == "agent"
                                ],
                            }
                        ),
                        flush=True,
                    )
                return run, scan
            finally:
                release.touch()
