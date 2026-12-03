"""Capture real unit histories for the three outcomes exercised by 06 AC-4 and AC-5."""

import asyncio
import shutil
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

import yaml
from temporalio.client import Client
from tests.acceptance.engine_walk import configured, fixture_agent, launch
from tests.acceptance.launch_walk import MANIFESTS, LaunchWalk
from tests.acceptance.test_03_manifest_and_compiler import FIXTURES
from tests.acceptance.test_04_launch import database

from mission_control.domain.engine.canonical_json import hash_bytes
from mission_control.domain.engine.temporal_names import (
    derive_run_workflow_id,
    derive_unit_workflow_id,
)

HISTORIES = Path(__file__).parents[1] / "checks" / "histories"
CASES = {
    "ac4": ("complete", "I have read the topic."),
    "ac5a": ("declined", "I can't help with that."),
    "ac5b": ("cut_short", "The SDKs are"),
}


def fixture_files(directory: Path, seed: Path, name: str) -> Path:
    outcome, text = CASES[name]
    manifest = yaml.safe_load((MANIFESTS / "f0.yaml").read_bytes())
    ref = {"ac4": "ac-4", "ac5a": "ac-5a", "ac5b": "ac-5b"}[name]
    manifest["workflow"]["environment"]["model"] = f"model:{ref}@1"
    if name != "ac4":
        manifest["workflow"]["stages"][0]["on_reject"] = "fail"
    model = yaml.safe_load((seed / "model/default@1.yaml").read_bytes())
    model["ref"] = f"model:{ref}@1"
    replies = model["body"]["scripts"]["scan"]["replies"]
    if name == "ac4":
        replies.insert(0, {"text": text})
    else:
        replies[:] = [{"text": text, "fault": "refusal" if outcome == "declined" else outcome}]
    (seed / "model" / f"{ref}@1.yaml").write_text(yaml.safe_dump(model), encoding="utf-8")
    path = directory / f"{name}.yaml"
    path.write_text(yaml.safe_dump(manifest, sort_keys=False), encoding="utf-8")
    return path


async def save_history(env: dict, run_id: str, name: str, stage: str = "scan") -> Path:
    tenant = yaml.safe_load(await asyncio.to_thread(Path(env["MC_INSTALLATION_FILE"]).read_bytes))[
        "tenant"
    ]
    root = derive_run_workflow_id(env["MC_INSTALLATION"], tenant["application"], UUID(run_id))
    client = await Client.connect(
        env["MC_TEMPORAL_ADDRESS"], namespace=env["MC_TEMPORAL_NAMESPACE"]
    )
    handle = client.get_workflow_handle(derive_unit_workflow_id(root, stage, 1))
    await asyncio.wait_for(handle.result(), 30)
    history = await handle.fetch_history()
    assert history.events[-1].HasField("workflow_execution_completed_event_attributes")
    await asyncio.to_thread(HISTORIES.mkdir, exist_ok=True)
    if name == "ac1":
        path = HISTORIES / f"ac1-{stage}.json"
    else:
        walk_name = "ac4" if name == "ac4" else "ac5"
        path = HISTORIES / f"{walk_name}-{CASES[name][0]}-{stage}.json"
    await asyncio.to_thread(path.write_text, history.to_json(), encoding="utf-8")
    return path


def assert_outcome(walk: LaunchWalk, run: str, name: str) -> None:
    fields = {"run_id": run}
    until = time.monotonic() + 120
    while time.monotonic() < until:
        view = walk.reply(walk.request("show_run", fields))
        if view["status"] == "ended":
            break
        if view["waiting"].get("person"):
            raise AssertionError(walk.reply(walk.request("list_units", fields)))
        time.sleep(0.25)
    assert view["status"] == "ended" and view["result"] == "completed", view
    assert view["accepted"] is (name == "ac4")
    scan, summary = walk.reply(walk.request("list_units", fields))["units"]
    outcome = CASES[name][0]
    assert scan["settlement"] == outcome and not scan["held"], scan
    with database(walk.env) as connection:
        entries = connection.execute(
            "SELECT kind, key, facts, body_inline, body_hash FROM mission_control.entry "
            "WHERE run_id=%s AND address='scan/attempt:1/session:1' ORDER BY seq",
            (run,),
        ).fetchall()
    assert entries[-1][0] == "session_ended"
    kinds = [entry[0] for entry in entries]
    if name == "ac4":
        repairs = [
            entry for entry in entries if entry[0] == "message" and "mc:repair:1:1" in entry[1]
        ]
        (repair,) = repairs
        expected = (
            b"Mission Control: these outputs are still owed: sdks. Submit each with submit_output."
        )
        inline = repair[3]
        if inline is None:
            assert repair[4] == hash_bytes(expected)
        else:
            assert bytes(inline) == expected
        assert kinds.count("output_submitted") == 1
    else:
        faults = [facts["kind"] for kind, _, facts, _, _ in entries if kind == "fault"]
        assert faults == [outcome] and "output_refused" not in kinds
        assert scan["status"] == "rejected" and summary["status"] == "cancelled"


def capture(cases: tuple[str, ...]) -> None:
    with TemporaryDirectory() as folder:
        directory = Path(folder)
        seed = directory / "seed"
        shutil.copytree(FIXTURES / "seed_f0", seed)
        manifests = {name: fixture_files(directory, seed, name) for name in cases}
        with configured(seed):
            for name, path in manifests.items():
                walk = LaunchWalk(path, {"topic": "agent SDKs"}, fixture_agent())
                run = launch(walk)["run_id"]
                print(f"{name} started {run}", flush=True)
                assert_outcome(walk, run, name)
                print(asyncio.run(save_history(walk.env, run, name)), flush=True)


if __name__ == "__main__":
    import sys

    capture(tuple(sys.argv[1:]) or tuple(CASES))
