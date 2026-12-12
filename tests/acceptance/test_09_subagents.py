"""09 section 18.2. A stage's roster and the provider's own `task` tool, through the real surfaces.

Built in another shape (MCB-27, the steward's audit): a roster is sealed into the stage's
configuration (`roster`, `max_alive`, `max_depth`); the provider's native `task` tool runs a child
under `SubagentCeilingMiddleware`, which reserves it through the child broker into the
`subagent_session`, `subagent_exchange` and `subagent_invocation` rows (`apply_child_invocation`);
the caller's log holds one `subagent_call` entry per `task` call (facts `call_id`, `tool`,
`status`, its body the child's answer), and each child writes its own log at
`<stage>/attempt:<n>/session:<m>/sub:<name>`. A native child shares its caller's model, so on
06's scripted model it replays its caller's script: its `task` and `submit_output` calls are not
in its tool list and are answered as invalid, and its last reply is the script's closing text.

Each walk goes `./dev send` (check, submit, owner approval, start), `./dev watch`, `./dev record`,
`missionctl open`; the rows are read as `mc_owner`, read-only.
"""

import asyncio
import json
from collections import defaultdict

import pytest
from tests.acceptance.catalog_seal_walk import reopen
from tests.acceptance.sdk_gateway_walk import dev_json, opened_tool
from tests.acceptance.support.receipts import note
from tests.acceptance.test_01_architecture import ROOT, read_env, run_dev
from tests.acceptance.test_04_launch import database
from tests.acceptance.test_08_agent_configuration import (
    command,
    fixture_server,  # noqa: F401 -- a pytest fixture, named by AC-8's `usefixtures`
    seed_ac3,
    shown,
)

from mission_control_db_contract.disposable import find_generated_folder

CRITERIA = (
    "AC-1",  # MCB-27: two subagents in one turn (the proof of the step).
    "AC-2",  # MCB-27: spawns refused in the call's own answer.
    "AC-3",  # MCB-27: three spawns of one name.
    "AC-4",  # MCB-27: a nested spawn; not built (a roster profile's own roster is refused).
    "AC-5",  # MCB-27: three drafts compile refuses; not built (refused at seal, uncoded).
    "AC-6",  # MCB-27: hooks carried down and before_subagent; not built (event absent).
    "AC-7",  # MCB-27: a worker lost during a spawn; not built (no session_sub_logs).
    "AC-8",  # MCB-27: a workflow with no roster runs as before.
    "AC-9",  # 09's issue of build step 4: the other verbs, copy/clean, on-the-spot profiles.
    "AC-10",  # MCB-31/11's issue: a child's text carried down.
    "AC-11",  # 14's issue of build step 4: a person asked when a spawn is above a ceiling.
)
DATA = ROOT / "tests/acceptance/data/09_subagents"
SKILL = ROOT / "tests/acceptance/data/08_agent_configuration/items/skill/ac-notes@1.yaml"
CALLER = "research/attempt:1/session:1"
ANSWER = "Three sources on deep agents."  # the scripts' closing text: each child's last reply


def put_items():
    command("catalog", "put", SKILL)
    for kind in ("instruction_part", "agent_profile", "model"):
        for path in sorted((DATA / "items" / kind).glob("*.yaml")):
            command("catalog", "put", path)


def run_to_end(manifest):
    """Send a manifest of file 2, watch it end, and read its record, rows and stage
    configuration."""
    put_items()
    sent = run_dev("send", str(DATA / "manifests" / manifest))
    assert sent.returncode == 0, (sent.stdout, sent.stderr)
    run = json.loads(sent.stdout)["run_id"]
    watched = run_dev("watch", run, "--timeout", "180")
    assert watched.returncode == 0, (watched.stdout, watched.stderr)
    view = command("run", "show", "--run-id", run)
    assert view["result"] == "completed" and view["accepted"], view
    entries = dev_json("record", run)["entries"]
    logs = defaultdict(list)
    for row in entries:
        logs[row["address"].rsplit("/entry:", 1)[0]].append(row)
    env = read_env()
    with database(env) as conn:
        tenant, hashes = conn.execute(
            "SELECT tenant_id, stage_configurations "
            "FROM mission_control.effective_run_configuration WHERE run_id=%s",
            (run,),
        ).fetchone()
        sessions = conn.execute(
            "SELECT name, profile, profile_hash, path, state "
            "FROM mission_control.subagent_session WHERE run_id=%s ORDER BY name",
            (run,),
        ).fetchall()
        invocations = conn.execute(
            "SELECT actor, call_id, reply FROM mission_control.subagent_invocation WHERE run_id=%s",
            (run,),
        ).fetchall()
    cfg = asyncio.run(reopen(env, tenant, hashes["research"]))
    spawns = {call: reply for actor, call, reply in invocations if actor == ""}
    note(run, "watch: completed", "run_show: accepted", f"record: {len(entries)} entries",
         f"subagent_session: {len(sessions)} rows", "stage configuration by hash")  # fmt: skip
    return run, logs, cfg, sessions, spawns


def subagent_calls(run, log):
    """The caller's `subagent_call` entries by call id, each with its opened answer."""
    calls = {}
    for row in log:
        if row["kind"] == "subagent_call":
            assert row["state"] == "closed" and row["facts"]["tool"] == "task", row
            assert row["facts"]["status"] == "ok", row
            calls[row["facts"]["call_id"]] = opened_tool(run, row["address"])["result"]
    return calls


def kinds(log, kind):
    return [row for row in log if row["kind"] == kind]


def test_ac_1_two_subagents_in_one_turn():
    """Differs from the spec: the launch plan has no roster line (`plan_lines` writes none), so the
    roster is read from the sealed stage configuration instead; a roster profile cannot name its
    own model (`_roster` refuses it `subagent_wider`), so each child's `model_call` names the
    caller's model; a child's configuration is derived when the stage is built, not sealed by hash,
    and its log opens with its first `model_call`, not a `session_started`; `sub`, `profile`, its
    hash and `path` are the `subagent_session` row's, not facts of the `subagent_call` entry."""
    run, logs, cfg, sessions, spawns = run_to_end("ac1.yaml")
    refs = ("agent_profile:ac-searcher@1", "agent_profile:ac-critic@1")
    hashes = {ref: shown(ref)["hash"] for ref in refs}
    roster = [(r["name"], r["ref"], r["hash"], r["workspace"]) for r in cfg["roster"]]
    assert roster == [
        (
            "searcher",
            "agent_profile:ac-searcher@1",
            hashes["agent_profile:ac-searcher@1"],
            "shared",
        ),
        ("reviewer", "agent_profile:ac-critic@1", hashes["agent_profile:ac-critic@1"], "shared"),
    ]
    assert cfg["max_alive"] == 2 and cfg.get("max_depth", 1) == 1
    searcher = cfg["roster"][0]
    assert list(searcher["capabilities"]) == ["skill:ac-notes@1"]
    assert [i["ref"] for i in searcher["instructions"]] == ["instruction_part:ac-search-brief@1"]

    caller = logs[CALLER]
    (started,) = kinds(caller, "session_started")
    parts = {p["part"] for p in opened_tool(run, started["address"])["placements"]}
    assert {"tool:task", "middleware:SubAgentMiddleware"} <= parts
    assert subagent_calls(run, caller) == {"call_1_0": ANSWER, "call_1_1": ANSWER}
    assert [(s[0], s[1], s[2], s[3], s[4]) for s in sessions] == [
        ("reviewer", "reviewer", hashes["agent_profile:ac-critic@1"], "native", "finished"),
        ("searcher", "searcher", hashes["agent_profile:ac-searcher@1"], "native", "finished"),
    ]
    assert spawns["call_1_0"]["address"] == f"{CALLER}/sub:searcher"
    assert spawns["call_1_1"]["address"] == f"{CALLER}/sub:reviewer"
    # Three model calls each: the caller's are not the children's, nor theirs the caller's.
    assert len(kinds(caller, "model_call")) == 3
    for name in ("searcher", "reviewer"):
        child = logs[f"{CALLER}/sub:{name}"]
        models = kinds(child, "model_call")
        assert len(models) == 3, child
        assert all(m["state"] == "closed" for m in models)
        assert {m["facts"]["model"] for m in models} == {"model:ac-delegate@1"}
        assert not kinds(child, "subagent_call") and not kinds(child, "session_started")
    assert set(logs) == {CALLER, f"{CALLER}/sub:searcher", f"{CALLER}/sub:reviewer"}


def test_ac_2_spawns_refused_in_the_answer():
    """Differs from the spec: a name the roster lacks is answered `SUBAGENT_UNKNOWN` by the
    middleware before the broker, so it writes no row; a spawn above `max_alive` is answered
    `SUBAGENT_CEILING` and its invocation row stores the code, with no `alive`, `limit` or `sub`;
    both close their `subagent_call` with status `ok` and the code as the answer's text. The four
    calls of one message run concurrently, so which of the three roster spawns meets the ceiling
    is read from the rows, not assumed to be the fourth."""
    run, logs, _, sessions, spawns = run_to_end("ac2.yaml")
    answers = subagent_calls(run, logs[CALLER])
    assert set(answers) == {"call_1_0", "call_1_1", "call_1_2", "call_1_3"}
    assert answers.pop("call_1_2") == "SUBAGENT_UNKNOWN" and "call_1_2" not in spawns
    (refused,) = [call for call, text in answers.items() if text == "SUBAGENT_CEILING"]
    assert sorted(text for call, text in answers.items() if call != refused) == [ANSWER, ANSWER]
    assert spawns[refused] == {"error": "SUBAGENT_CEILING"}
    assert set(spawns) == set(answers)
    assert len(sessions) == 2 and {s[3] for s in sessions} == {"native"}
    admitted = {spawns[call]["address"] for call in answers if call != refused}
    assert admitted == {f"{CALLER}/sub:{s[0]}" for s in sessions}
    assert set(logs) == {CALLER, *admitted}


def test_ac_3_three_spawns_of_one_name():
    """Differs from the spec only in where `sub` is read: the `subagent_session` names and the
    reservation's `address`. Two spawns of `searcher` in one message and one in the next."""
    run, logs, _, sessions, spawns = run_to_end("ac3.yaml")
    calls = ("call_1_0", "call_1_1", "call_2_0")
    assert subagent_calls(run, logs[CALLER]) == dict.fromkeys(calls, ANSWER)
    assert [(s[0], s[1], s[3], s[4]) for s in sessions] == [
        (name, "searcher", "native", "finished")
        for name in ("searcher", "searcher.2", "searcher.3")
    ]
    assert spawns["call_2_0"]["name"] == "searcher.3"
    subs = {f"{CALLER}/sub:{name}" for name in ("searcher", "searcher.2", "searcher.3")}
    assert set(logs) == {CALLER, *subs}
    for sub in subs:
        assert len(kinds(logs[sub], "model_call")) == 4, logs[sub]


@pytest.mark.usefixtures("fixture_server")
def test_ac_8_no_roster_runs_as_before():
    """08's AC-3 walked unchanged (06's AC-1 F0 run is its own file's). Its stage has no roster:
    no `task` tool and no `SubAgentMiddleware` among its placements, no `subagent_call`, and no
    child log."""
    from tests.acceptance.configured_worker_walk import assert_worker_run, run_ac3

    seed_ac3()
    out = find_generated_folder(ROOT) / "runs"
    seal = run_ac3(out)
    assert_worker_run(out, seal, shown("mcp_server:fixture@1")["definitions_hash"])
    run = seal["run_id"]
    entries = dev_json("record", run)["entries"]
    assert not [row for row in entries if row["kind"] == "subagent_call"]
    assert not [row for row in entries if "/sub:" in row["address"]]
    (started,) = [row for row in entries if row["kind"] == "session_started"]
    parts = {p["part"] for p in opened_tool(run, started["address"])["placements"]}
    assert "tool:task" not in parts and "middleware:SubAgentMiddleware" not in parts
    assert not any(part.startswith("subagent:") for part in parts)
