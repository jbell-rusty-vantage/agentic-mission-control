"""Hold four scripted readers, queue an independent mission, steer siblings and reopen the answers.

Use only on a disposable stack with four permits and the session2-loop fixture. Supply
the same empty marker directory that loop_chat_gateway.py watches with --holds.
"""

import argparse
import base64
import hashlib
import json
import os
import time
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

import yaml
from tools.dev.runs import Client, pages
from tools.fixtures.graph.graph_map_fixture import reopen
from tools.fixtures.graph.graph_operator_fixture import OWNER
from tools.fixtures.graph.graph_session import ROOT, save
from tools.fixtures.graph.graph_session_two import check
from tools.fixtures.graph.graph_steering_fixture import post, refused
from tools.fixtures.graph.provision_catalog_fixture import OPS, Fixture, require

from mission_control.adapters.local.missionctl_profile import read_profile_file


def workflow(count):
    template = yaml.safe_load(Path(__file__).with_name("graph_steering_control.yaml").read_bytes())
    doc = template["workflow"]
    doc["key"] = f"capacity-read-{count}"
    doc["environment"] = {
        "provider": "provider:deep_agents@0.7.43",
        "model": "model:session2-loop@1",
    }
    doc["inputs"] = [{"name": "original", "schema": "schema:text@1"}]
    agent = doc["stages"][1]
    agent["inputs"][0].update(
        {"from": "inputs.original", "needs": {"form": "text", "opened": True}}
    )
    doc["stages"] = [json.loads(json.dumps({**agent, "key": f"read{i}"})) for i in range(count)]
    return yaml.safe_dump(template, sort_keys=False).encode()


def launch(author, owner, folder, count, marker):
    body = workflow(count)
    checked = check(author, body, folder, "workflow")
    require(checked.get("outcome") == "passed", str(checked.get("refusals"))[:500])
    seal = author.call(
        "launch_submit",
        {
            "workflow_id": checked["workflow_id"],
            "lock_hash": checked["lock"]["hash"],
            "inputs": {"original": marker},
        },
        body,
    )
    run = seal["run_id"]
    save(folder / "submission.json", seal)
    plan = owner.call("launch_plan", {"run_id": run})
    approval = owner.call("launch_approval", {"approval_id": seal["approval_id"]})
    keys = ("configuration_hash", "plan_hash", "renderer_version")
    require(
        approval["state"] == "pending"
        and all(plan[k] == approval[k] for k in keys)
        and all(plan[k] == seal[k] for k in keys[:2]),
        "Plan changed",
    )
    owner.call(
        "launch_approve",
        {k: plan[k] for k in keys} | {"approval_id": seal["approval_id"], "answer": "yes"},
    )
    owner.call("launch_start", {"run_id": run})
    print(count, run, flush=True)
    return run


def observe(owner, run, condition, timeout=40):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        units = list(pages(owner.read, run, "run_units", "units"))
        if condition(units):
            return units
        time.sleep(0.15)
    raise ValueError(f"{run} did not reach the expected state")


def correct(author, target, value):
    data = value.encode()
    ref = "correction"
    digest = "sha256:" + hashlib.sha256(data).hexdigest()
    grant = post(
        author,
        "control_add_context",
        {"target": target, "ref": ref, "data_base64": base64.b64encode(data).decode()},
        uuid4().hex,
    )
    require(grant["state"] == "granted", "No context grant")
    file = {"ref": ref, "hash": digest, "purpose": "source"}
    envelope = {"target": target, "kind": "add_context", "payload": {"attachments": [file]}}
    key = uuid4().hex
    first = post(author, "control_command", envelope, key)
    require(
        first["state"] == "accepted" and post(author, "control_command", envelope, key) == first,
        "Bad replay",
    )
    stale = {**envelope, "target": {**target, "generation": 2}}
    refusal = refused(author, "control_command", stale, uuid4().hex)
    require(refusal["code"] == "TARGET_UNAVAILABLE", "A new generation inherited a file grant")
    sibling = {**envelope, "target": {**target, "address": "read1"}}
    denied = refused(author, "control_command", sibling, uuid4().hex)
    require(denied["code"] == "TARGET_UNAVAILABLE", "An adjacent reader inherited a file grant")
    changed = refused(
        author,
        "control_command",
        {**stale, "kind": "tell", "payload": {"message": "This generation is unavailable."}},
        uuid4().hex,
    )
    require(changed["code"] == "TARGET_CHANGED", "A stale message was routed")
    return {
        "grant": grant,
        "envelope": envelope,
        "accepted": first,
        "refused": refusal,
        "sibling": denied,
        "generation": changed,
    }


def exercise(owner, author, args, *, observer=None):
    proof = {}
    expected = ["source-" + uuid4().hex, "source-" + uuid4().hex]
    armed, reached, release = [
        args.holds / ("reader." + i) for i in ("armed", "reached", "release")
    ]
    require(not any(p.exists() for p in [armed, reached, release]), "Hold markers in use")
    armed.touch(exist_ok=False)
    runs = []
    try:
        try:
            primary = launch(author, owner, args.out / "primary", 4, expected[0])
            runs.append(primary)

            def busy(rows):
                if (
                    not reached.exists()
                    or len(rows) != 4
                    or any(r["status"] != "running" for r in rows)
                ):
                    return False
                calls = list(pages(owner.read, primary, "run_entries", "entries"))
                return (
                    len(
                        {
                            c["address"].split("/")[0]
                            for c in calls
                            if c["kind"] == "model_call" and c["state"] == "open"
                        }
                    )
                    == 4
                )

            proof["busy"] = observe(owner, primary, busy)
            queued = launch(author, owner, args.out / "queued", 1, expected[1])
            runs.append(queued)
            proof["queued"] = observe(
                owner,
                queued,
                lambda u: len(u) == 1 and u[0]["wait_reason"] == "worker_capacity",
                10,
            )
            save(args.out / "wait.json", proof)
            markers = [expected[0]] * 4
            if args.steer:
                changes = []
                for i in (0, 2):
                    markers[i] = "correction-" + uuid4().hex
                    target = {
                        "run_id": primary,
                        "address": f"read{i}",
                        "attempt": 1,
                        "generation": 1,
                    }
                    changes.append((target, markers[i]))
                if observer:
                    commands = observer.concurrent(author, changes)
                else:
                    commands = [correct(author, target, value) for target, value in changes]
                proof["commands"] = commands
                save(args.out / "commands.json", commands)
            if observer:
                observer.live(owner, primary)
            if args.barrier:
                deadline = time.monotonic() + 50
                while not (args.out / "continue").is_file():
                    require(time.monotonic() < deadline, "Barrier timeout")
                    time.sleep(0.2)
            proof["released"] = datetime.now(UTC).isoformat()
        finally:
            release.touch()
        for run, answers in [(primary, markers), (queued, [expected[1]])]:
            observe(
                owner,
                run,
                lambda rows, batch=answers: (
                    len(rows) == len(batch) and all(r["status"] == "accepted" for r in rows)
                ),
                65,
            )
            results = [reopen(owner, run, f"read{i}", "answer") for i in range(len(answers))]
            require([v for _, v in results] == answers, "Crossed or lost context")
            proof[run] = results
        if observer:
            observer.ended(owner, primary)
        proof["runs"] = runs
        save(args.out / "result.json", proof)
        print("verified", *runs, flush=True)
    except Exception:
        for run in runs:
            if owner.call("run_show", {"run_id": run})["status"] != "ended":
                owner.call("control_stop", {"run_id": run})
        raise
    finally:
        for p in [armed, reached, release]:
            p.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=UUID, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--holds", type=Path, required=True)
    parser.add_argument("--steer", action="store_true")
    parser.add_argument("--barrier", action="store_true")
    args = parser.parse_args()
    require(
        (ROOT / "deployments/local/.generated/disposable-project").read_text().strip()
        == str(args.project)
        and os.environ["COMPOSE_PROJECT_NAME"] == "mc-disposable-" + str(args.project),
        "Disposable only",
    )
    args.out.mkdir(parents=True, exist_ok=False)
    fixture = Fixture(OWNER, None, {}, "capacity-" + uuid4().hex[:8] + "-")
    actor = fixture.mint(
        "author",
        "agent",
        "steerer",
        [*OPS, "control_command", "control_add_context"],
        ["provider:deep_agents", "model:session2-loop", "schema:text", "transfer_profile:standard"],
    )
    owner = Client(read_profile_file(OWNER))
    author = Client(read_profile_file(Path(actor["profile_file"])))
    try:
        exercise(owner, author, args)
    finally:
        owner.http.close()
        author.http.close()


if __name__ == "__main__":
    main()
