"""Exercise the scripted worker and the remote-definition pin through a disposable installation."""

import json
from time import monotonic, sleep

from tests.acceptance.sdk_gateway_walk import approve_start, dev_json, opened_tool, submit
from tests.acceptance.support.receipts import note
from tests.acceptance.test_08_agent_configuration import DATA, command, read_env, run_dev, shown
from tools.dev.runs import open_client, record


def run_ac3(destination):
    profile = read_env()["MC_INSTALLATION"]
    seal = submit(DATA / "manifests/ac3.yaml", destination, profile)
    approve_start(seal["run_id"], destination, profile, ac3=True)
    return seal


def assert_worker_run(destination, seal, definition_hash):
    run = seal["run_id"]
    out = destination / run
    profile = read_env()["MC_INSTALLATION"]
    watched = run_dev("watch", run, "--timeout", "120", "--profile", profile)
    (out / "watch.jsonl").write_text(watched.stdout, encoding="utf-8")
    assert watched.returncode == 0, (watched.stdout, watched.stderr)
    exported = dev_json("evidence", run, "--out", out, "--objective", "08 AC-3 scripted worker.")
    assert not exported["disagree"]
    receipt = json.loads((out / "receipt.json").read_bytes())
    assert receipt["run"]["result"] == "completed" and receipt["run"]["accepted"]
    (output,) = receipt["outputs"]
    assert output["name"] == "report" and output["matches"]
    entries = dev_json("record", run)["entries"]
    (out / "record.json").write_text(json.dumps(entries, indent=2), encoding="utf-8")
    (session,) = [row for row in entries if row["kind"] == "session_started"]
    header = opened_tool(run, session["address"])
    (out / "session-started.json").write_text(json.dumps(header, indent=2), encoding="utf-8")
    placements = {p["part"]: p["hash"] for p in header["placements"]}
    for part in (
        "skill:skill:ac-notes@1",
        "skill:skill:ac-style@1",
        "mcp:mcp_server:fixture@1",
        "hook:hook:protect@1",
        "middleware:TodoListMiddleware",
        "middleware:ModelCallLimitMiddleware",
    ):
        assert placements[part].startswith("sha256:") and len(placements[part]) == 71
    assert placements["mcp:mcp_server:fixture@1"] == definition_hash
    (load,) = [row for row in entries if row["kind"] == "skill_loaded"]
    assert load["facts"]["skill"] == "skill:ac-notes@1"
    assert load["uses"] == [
        {"ref": "skill:ac-notes@1", "hash": placements["skill:skill:ac-notes@1"]}
    ]
    (hook,) = [row for row in entries if row["kind"] == "hook_ran"]
    assert (
        hook["facts"].items()
        >= {
            "event": "before_file_edit",
            "hook": "hook:protect@1",
            "outcome": "refused",
            "subject": "/protected/out.md",
        }.items()
    )
    assert hook["uses"] == [{"ref": "hook:protect@1", "hash": placements["hook:hook:protect@1"]}]
    tools = {r["facts"]["tool"]: r for r in entries if r["kind"] == "tool_call"}
    for name in ("write_todos", "mcp__fixture__lookup"):
        assert tools[name]["state"] == "closed" and tools[name]["facts"]["status"] == "ok"
    lookup = opened_tool(run, tools["mcp__fixture__lookup"]["address"])
    assert lookup["arguments"] == {"query": "deep agents"} and "fixture: deep agents" in str(
        lookup["result"]
    )
    write = opened_tool(run, tools["write_file"]["address"])
    assert write["arguments"]["file_path"] == "/protected/out.md"
    assert (
        write["result"] == "Refused by hook `hook:protect@1`: Nothing under /protected/ is written."
    )
    note(run, "watch: completed", "evidence: receipt accepted, report matches",
         f"record: {len(entries)} entries", f"open {session['address']}: placements",
         "open of mcp__fixture__lookup and write_file")  # fmt: skip
    print(
        json.dumps({"run_id": run, "receipt": str(out / "receipt.json"), "external_spend_usd": 0})
    )


def changed_definitions(switch, destination):
    profile = read_env()["MC_INSTALLATION"]
    ref = "mcp_server:fixture@1"
    before = shown(ref)
    switch.touch()
    try:
        stopped = run_ac3(destination)
        run = stopped["run_id"]
        client = open_client(profile)
        try:
            deadline = monotonic() + 120
            while True:
                rows = record(client, run, [], None, None)["entries"]
                faults = [row for row in rows if row["kind"] == "fault"]
                if faults:
                    break
                assert monotonic() < deadline, rows
                sleep(0.3)
        finally:
            client.http.close()
        assert all(row["kind"] != "model_call" for row in rows)
        (fault,) = faults
        facts = fault["facts"]
        note(run, f"record: fault {facts['code']}/{facts['reason']}, no model_call")
        assert (
            fault["facts"]["code"] == "REMOTE_DEFINITIONS_CHANGED"
            and fault["facts"]["reason"] == "added"
        )
        assert fault["uses"] == [{"ref": ref, "hash": before["hash"]}]
        (destination / run / "refused-record.json").write_text(
            json.dumps(rows, indent=2), encoding="utf-8"
        )
        approved = command("catalog", "approve", "tools", "--ref", ref, "--profile", profile)
        new = shown(ref)
        assert approved["changed"] and set(new["tools"]) == {"lookup", "lookup_more"}
        assert new["definitions_hash"] == approved["definitions_hash"] != before["definitions_hash"]
        recovered = run_ac3(destination)
        for field in ("run_id", "approval_id", "lock_hash", "configuration_hash"):
            assert recovered[field] != stopped[field], field
        assert_worker_run(destination, recovered, new["definitions_hash"])
        (destination / recovered["run_id"] / "definition-recovery.json").write_text(
            json.dumps(
                {
                    "prior_run": run,
                    "prior_definition_hash": before["definitions_hash"],
                    "approval": approved,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
    finally:
        switch.unlink(missing_ok=True)
        command("catalog", "approve", "tools", "--ref", ref, "--profile", profile)
