"""Exercise live next-turn commands and reopen accepted products from an independent client."""

import argparse
import asyncio
import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from uuid import UUID, uuid4

from tools.dev.planes import read_env_file
from tools.dev.runs import Client, pages
from tools.fixtures.graph.graph_map_fixture import reopen
from tools.fixtures.graph.graph_session import save
from tools.fixtures.graph.provision_catalog_fixture import OPS, ROOT, Fixture

from mission_control.adapters.local.missionctl_profile import read_profile_file
from mission_control.adapters.postgres.postgres_run_ledger import PostgresRunLedger
from mission_control.adapters.postgres.scope import AsyncpgLoginPool
from mission_control.bootstrap.process_settings import read_settings
from mission_control.domain.engine.unit_wire import UnitRef


def prepare(args):
    fixture = Fixture(args.owner, None, {}, "s3-" + uuid4().hex[:8] + "-")
    author = fixture.mint(
        "author",
        "agent",
        "steerer",
        [*OPS, "control_add_context", "control_command"],
        ["provider:deep_agents", "model:session2-loop", "transfer_profile:standard", "schema:text"],
    )
    reader = fixture.mint(
        "reader",
        "agent",
        "observer",
        [
            "run_show",
            "run_units",
            "run_entries",
            "run_entry",
            "run_output",
            "run_output_body",
        ],
        [],
    )
    save(args.out / "profiles.json", {"author": author, "reader": reader})


def client(profiles, role):
    return Client(read_profile_file(Path(profiles[role]["profile_file"])))


def post(session, op, data, rid):
    response = session.http.post(f"/v1/acts/{op}", json=data, headers={"MC-Request-Id": rid})
    result = response.json()
    if response.status_code != 200 or result.get("reply") is None:
        raise ValueError((op, response.status_code, result.get("refusals")))
    return result["reply"]["receipt"]


def refused(session, op, data, rid):
    """The first refusal an act gets: since U23 a failure is a refusal, never a receipt."""
    response = session.http.post(f"/v1/acts/{op}", json=data, headers={"MC-Request-Id": rid})
    result = response.json()
    if response.status_code == 200 or not result.get("refusals"):
        raise ValueError((op, response.status_code, "was not refused", result.get("reply")))
    return result["refusals"][0]


async def late_claimant(loss):
    scope = dict(loss["unit"])
    for key in ("run_id", "tenant"):
        scope[key] = UUID(scope[key])
    unit = UnitRef(**scope)
    conf = read_settings("work", read_env_file(ROOT / "deployments/local/.generated/local.env"))
    pool = AsyncpgLoginPool("mc_unit", conf.login_url("mc_unit"))
    try:
        return await PostgresRunLedger(pool).mark_command_applied(
            unit, loss["generation"], loss["received"], UUID(loss["claimant"]), "late_test_delivery"
        )
    finally:
        await pool.close()


def grant_reader(args, run):
    folder = args.out / "steering-control" / run
    profiles = json.loads((args.reader_profiles or args.out / "profiles.json").read_bytes())
    owner = Client(read_profile_file(args.owner))
    try:
        grants = [
            post(
                owner,
                "access_record_grant",
                {
                    "run_id": run,
                    "reader": profiles["reader"]["principal"],
                    "prefix": address,
                    "enabled": True,
                },
                uuid4().hex,
            )
            for address in ("read", "write")
        ]
        save(
            folder
            / (
                f"reader-grants-{profiles['reader']['principal']}.json"
                if args.reader_profiles
                else "reader-grants.json"
            ),
            grants,
        )
        assert all(g["state"] == "granted" for g in grants)
    finally:
        owner.http.close()


def verify(args, run):
    folder = args.out / "steering-control" / run
    original = json.loads((folder / "commands.json").read_bytes())
    profiles = json.loads((args.reader_profiles or args.out / "profiles.json").read_bytes())
    reader = client(profiles, "reader")
    try:
        source, source_bytes = reopen(reader, run, "write", "source")
        answer, answer_bytes = reopen(reader, run, "read", "answer")
        rows = list(pages(reader.read, run, "run_entries", "entries", address="read"))
    finally:
        reader.http.close()
    actual = [r for r in rows if r["kind"] == "input_opened"]
    attachment = original["attachment"]
    expected = (folder / attachment["ref"]).read_bytes().decode()
    assert re.fullmatch(r"source-[0-9a-f]{32}", source_bytes)
    assert source_bytes != answer_bytes and answer_bytes == expected
    assert source["revision_id"] != answer["revision_id"]
    assert len([r for r in actual if r["facts"]["hash"] == attachment["hash"]]) == 1
    command = original["commands"][-1]["delivered"]
    opened = next(row for row in actual if row["facts"]["binding"] == attachment["ref"])
    calls = [row for row in rows if row["kind"] == "model_call"]
    asking = next(
        row for row in calls if row["facts"]["history_last"] == f"mc:command:{command['received']}"
    )
    using = next(row for row in calls if row["position"] > opened["position"])
    assert (
        command["applied"]
        < asking["position"]
        < opened["position"]
        < using["position"]
        < answer["submission_position"]
        <= answer["acceptance_position"]
    )
    assert opened["facts"]["path"].endswith("/" + attachment["ref"])
    report = {
        "run_id": run,
        "source": source,
        "answer": answer,
        "source_bytes": source_bytes,
        "asking_turn": asking["key"],
        "opened_at": opened["position"],
        "using_turn": using["key"],
        "answer_bytes": answer_bytes,
        "file_opens": actual,
        "reader": profiles["reader"]["principal"],
        "model_calls": [r for r in rows if r["kind"] == "model_call"],
    }
    save(
        folder
        / (
            f"independent-answer-{profiles['reader']['principal']}.json"
            if args.reader_profiles
            else "independent-answer.json"
        ),
        report,
    )
    print(
        json.dumps({"run": run, "answer": answer_bytes, "revision": answer["revision_id"]}),
        flush=True,
    )


def restart_worker(fault_folder=None):
    install = ROOT / "deployments/local/.generated"
    assert (
        install / "disposable-project"
    ).read_text().strip() == "3d0c8fe2-953b-4a7f-be21-96f956aec77a"
    bind = Path(os.environ["TEMP"]) / "graph-session1-ks-runtime/worker-binding.json"
    assert bind.exists()
    params = [sys.executable, str(ROOT / "tools/dev/stack.py"), "restart", "work"]
    if fault_folder:
        hook = ROOT / "tests/conformance/fixtures/command_worker_loss"
        params += [
            "--set",
            f"PYTHONPATH={hook}{os.pathsep}{ROOT}",
            "--set",
            f"STEERING_LOSS_FIXTURE={fault_folder}",
        ]
    subprocess.run(
        params,
        cwd=ROOT,
        env={
            **os.environ,
            "DEV_LEDGER_DIR": str(install / "profile"),
            "MC_KNOWLEDGE_BINDING_FILE": str(bind),
        },
        check=True,
    )


def exercise_control(args, run, target, folder, steerer, release, job):
    owner = Client(read_profile_file(args.owner))
    try:
        root = {**target, "address": "", "attempt": 0}
        kind = "stop" if args.control == "stop-prefix" else args.control
        request = {
            "kind": kind,
            "target": {**root, "address": "read"}
            if args.control == "stop-prefix"
            else root
            if kind in ("pause", "stop")
            else target,
            "payload": {"message": "Save the draft."} if kind == "interrupt" else {},
        }
        caller = owner if kind in ("stop", "pause") else steerer
        rid = uuid4().hex
        receipt = post(caller, "control_command", request, rid)
        proof = {"run_id": run, "request": request, "request_id": rid, "received": receipt}
        save(folder / "control.json", proof)
        assert receipt["state"] in ("accepted", "applied"), receipt
        if kind == "pause":
            assert owner.read("run_show", {"run_id": run})["status"] == "paused"
            release.touch()
            deadline = time.monotonic() + 24
            while time.monotonic() < deadline:
                units = owner.read("run_units", {"run_id": run})["units"]
                if any(row["address"] == "read" and row["status"] == "paused" for row in units):
                    proof["parked_units"] = units
                    break
                time.sleep(0.2)
            invalid = {"kind": "resume", "target": root, "payload": {"pause_ref": "stale"}}
            proof["wrong_resume"] = refused(owner, "control_command", invalid, uuid4().hex)
            good = {**invalid, "payload": {"pause_ref": receipt["pause_ref"]}}
            proof["resume"] = post(owner, "control_command", good, uuid4().hex)
            save(folder / "control.json", proof)
            assert (
                proof["wrong_resume"]["code"] == "TARGET_CHANGED"
                and proof["resume"]["state"] == "applied"
            )
        release.touch()
        if job.wait(timeout=150):
            raise ValueError("Control run failed after release")
        proof["applied"] = post(caller, "control_command", request, rid)
        proof["final"] = owner.read("run_show", {"run_id": run})
        lookup = {"run_id": run, "sender": receipt["actor"], "id": receipt["request_id"]}
        proof["reopened_command"] = owner.read("control_command_show", lookup)["receipt"]
        assert proof["reopened_command"]["applied"] == proof["applied"]["applied"]
        if args.control == "stop-prefix":
            units = owner.read("run_units", {"run_id": run})["units"]
            assert {u["address"]: u["status"] for u in units} == {
                "write": "accepted",
                "read": "cancelled",
            }
            proof["units"] = units
        proof["boundaries"] = [
            r
            for r in pages(owner.read, run, "run_entries", "entries", address="read")
            if r["kind"]
            in {"addition", "relay", "session_started", "session_ended", "model_call", "point"}
        ]
        save(folder / "control.json", proof)
        assert proof["applied"]["state"] == "applied"
        assert proof["final"]["result"] == ("stopped" if args.control == "stop" else "completed")
        if kind == "pause":
            assert "parked_units" in proof
        if kind == "relay":
            assert any(row["kind"] == "relay" for row in proof["boundaries"])
            assert any(
                "session:2/" in row["address"] and row["kind"] == "model_call"
                for row in proof["boundaries"]
            )
    finally:
        owner.http.close()


def run_case(args):
    profiles = json.loads((args.out / "profiles.json").read_bytes())
    steerer, reader = client(profiles, "author"), client(profiles, "reader")
    armed = args.holds / "reader.armed"
    release = args.holds / "reader.release"
    reached = args.holds / "reader.reached"
    if any(path.exists() for path in (armed, reached, release)):
        raise ValueError("A previous control owns these hold markers")
    fault_folder = None
    if args.fault:
        fault_folder = args.out / "loss" / uuid4().hex
        fault_folder.mkdir(parents=True)
        restart_worker(fault_folder)
    armed.touch(exist_ok=False)
    started = time.time_ns()
    job = subprocess.Popen(
        [
            sys.executable,
            "-u",
            str(ROOT / "tools/dev/graph_loop_fixture.py"),
            "run",
            "--case",
            "steering-control",
            "--out",
            str(args.out),
            "--author",
            profiles["author"]["profile_file"],
            *(["--expect-steering-stop"] if args.stop_race or args.control == "stop" else []),
        ],
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": str(ROOT)},
    )
    try:
        deadline = time.monotonic() + 75
        while not reached.exists():
            if job.poll() is not None or time.monotonic() > deadline:
                raise RuntimeError("Worker did not reach the scripted reader")
            time.sleep(0.1)
        starts = [
            p
            for p in (args.out / "steering-control").glob("*/start.json")
            if p.stat().st_mtime_ns >= started
        ]
        assert len(starts) == 1
        folder = starts[0].parent
        run = json.loads(starts[0].read_bytes())["run_id"]
        target = {"run_id": run, "address": "read", "attempt": 1, "generation": 1}
        if args.control:
            exercise_control(args, run, target, folder, steerer, release, job)
            return
        name = "B" if args.arm == "chapter" else "correction"
        value = b"B0" if args.arm == "chapter" else ("correction-" + uuid4().hex).encode()
        digest = "sha256:" + hashlib.sha256(value).hexdigest()
        (folder / name).write_bytes(value)
        attachment = {"ref": name, "hash": digest, "purpose": "source"}
        register = {"target": target, "ref": name, "data_base64": base64.b64encode(value).decode()}
        file_grant = post(steerer, "control_add_context", register, uuid4().hex)
        assert file_grant["state"] == "granted", file_grant
        commands = []
        envelope = {
            "target": target,
            "kind": "add_context",
            "payload": {"attachments": [attachment]},
        }
        tell = {"target": target, "kind": "tell", "payload": {"message": "Cite B."}}
        for item in [tell, envelope] if args.arm == "chapter" else [envelope]:
            rid = uuid4().hex
            first = post(steerer, "control_command", item, rid)
            duplicate = post(steerer, "control_command", item, rid)
            conflict = refused(
                steerer, "control_command", {**tell, "payload": {"message": "Changed."}}, rid
            )
            commands.append(
                {
                    "request_id": rid,
                    "envelope": item,
                    "acceptance": first,
                    "replay": duplicate,
                    "conflict": conflict,
                }
            )
            assert (
                first["state"] == "accepted"
                and first == duplicate
                and conflict["code"] == "CONTENT_CONFLICT"
            ), commands
        stale = refused(
            steerer, "control_command", {**tell, "target": {**target, "attempt": 2}}, uuid4().hex
        )
        assert stale["code"] == "TARGET_CHANGED", stale
        deny = reader.http.post(
            "/v1/acts/control_command", json=tell, headers={"MC-Request-Id": uuid4().hex}
        )
        assert deny.status_code != 200 or deny.json().get("reply") is None
        proof = {
            "target": target,
            "arm": args.arm,
            "attachment": attachment,
            "grant": file_grant,
            "commands": commands,
            "stale": stale,
            "reader_denial": deny.json(),
            "observed": reader.read("run_show", {"run_id": run}),
        }
        save(folder / "commands.json", proof)
        if args.stop_race:
            owner = Client(read_profile_file(args.owner))
            try:
                proof["stop"] = owner.call("control_stop", {"run_id": run})
            finally:
                owner.http.close()
        if fault_folder:
            save(fault_folder / "arm.json", {"run_id": run, "point": args.fault})
        release.touch()
        if fault_folder:
            deadline = time.monotonic() + 45
            while not (fault_folder / "lost.json").is_file() and time.monotonic() < deadline:
                time.sleep(0.1)
            restart_worker()
            proof["worker_loss"] = json.loads((fault_folder / "lost.json").read_bytes())
            proof["worker_loss"]["fixture"] = str(fault_folder)
            save(folder / "commands.json", proof)
        if job.wait(timeout=140):
            raise ValueError("Launcher failed after release")
        for command in commands:
            command["delivered"] = post(
                steerer, "control_command", command["envelope"], command["request_id"]
            )
        if args.fault:
            late = asyncio.run(late_claimant(proof["worker_loss"]))
            proof["late_claim_disposition"] = late
            assert late["state"] == ("stale_claimant" if args.fault == "claim" else "applied"), late
        save(folder / "commands.json", proof)
        if args.stop_race:
            assert all(
                c["delivered"]["state"] == "stopped" and c["delivered"]["applied"] is None
                for c in commands
            )
            owner = Client(read_profile_file(args.owner))
            try:
                absent = owner.read(
                    "run_output",
                    {
                        "run_id": run,
                        "address": "read",
                        "attempt": 1,
                        "revision": 1,
                        "output": "answer",
                    },
                )
                assert absent["state"] == "absent", absent
                save(folder / "stopped-answer.json", absent)
            finally:
                owner.http.close()
            return
        assert all(c["delivered"]["state"] == "applied" for c in commands), commands
        print(json.dumps({"run": run, "applied": [c["delivered"] for c in commands]}), flush=True)
        grant_reader(args, run)
        verify(args, run)
    finally:
        if reached.exists():
            release.touch()
        if job.poll() is None:
            job.wait(timeout=145)
        for path in (release, reached, armed):
            path.unlink(missing_ok=True)
        steerer.http.close()
        reader.http.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["prepare", "run", "grant", "verify"])
    parser.add_argument("--arm", choices=["chapter", "fresh"], default="chapter")
    parser.add_argument("--run-id")
    parser.add_argument("--reader-profiles", type=Path)
    parser.add_argument("--fault", choices=["claim", "apply"])
    parser.add_argument("--stop-race", action="store_true")
    parser.add_argument("--control", choices=["pause", "stop", "stop-prefix", "interrupt", "relay"])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--holds", type=Path)
    parser.add_argument(
        "--owner",
        type=Path,
        default=ROOT / "deployments/local/.generated/profile/.missionctl/belllabs-local.json",
    )
    args = parser.parse_args()
    if args.action == "prepare":
        prepare(args)
    elif args.action == "grant":
        grant_reader(args, args.run_id)
    elif args.action == "verify":
        verify(args, args.run_id)
    else:
        run_case(args)
