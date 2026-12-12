"""11 section 18.2. The Window keeper's compaction and relay, through the real surfaces.

Every walk puts its items with `missionctl catalog put`, sends its manifest with `./dev send`
(compose, submit, the owner's approval, start), and reads the session's log with `missionctl run
entries` and `run entry`. Only the model is replaced, by 06's scripted model: its `usage` is the
occupancy the Window keeper reads, and its `summaries` are the summaries.

The built shape (MCB-32's `SessionWindowKeeper` and `KeeperSlotMiddleware`) differs from the spec's
words in these ways, which every walk below follows:
- the lines are `WindowSettings.move`'s: the soft line is 70% of the working window, the
  hard line 85%, the tail kept a tenth of it; a window of 4,000 gives 2,800, 3,400 and 400;
- `model_call` holds `tokens_by_source` `{"model": n}` and no `sources`; `history_count` counts the
  request's messages without the system message (the spec counts it);
- the keep block is the canonical JSON of `situation`, `inputs`, `feedback`, `owed` and `checklist`,
  carried in the `compaction` body and sent as the message `mc:keep:<attempt>:<session>:<n>`; no
  `addition` entry and no `checklist` entry is written, and no compaction hook is raised;
- a relayed session's opening is followed by the message `mc:relay:<attempt>:<session>`, which
  carries the relay's summary and keep block; the reply that asked the relay is stored, so the
  next session's first call is the script's next reply.

AC-1, AC-2, AC-3 and AC-8 have no walk: see their lines in `CRITERIA`.
"""

import json
from pathlib import Path
from time import monotonic, sleep
from uuid import UUID

import yaml
from tests.acceptance.process_crash import kill_worker
from tests.acceptance.provider_resume_walks import _entries, _read_body, _wait_reached
from tests.acceptance.support.receipts import note
from tests.acceptance.test_01_architecture import ROOT, read_env, run_dev
from tests.acceptance.test_08_agent_configuration import DATA as DATA_08
from tests.acceptance.test_08_agent_configuration import command

from mission_control.adapters.providers.deep_agents.checkpoint_store import thread_id

CRITERIA = (
    "AC-1",  # MCB-31: not built. No Window composer (`NoWindowComposer`: every check warns
    # FORECAST_UNAVAILABLE), no `compose_config`, no `read_standing_text`, no forecast line.
    "AC-2",  # MCB-31: not built. Of its findings only `context`'s unknown keys and
    # INLINE_OVER_BUDGET exist; CONTEXT_MISPLACED and the draft check's window findings do not.
    "AC-3",  # MCB-31: not built. `model_call` holds no `sources`, `count_level` or `counter`.
    "AC-4",  # MCB-32: a compaction by the Window keeper's ladder.
    "AC-5",  # MCB-32: a relay, by the mode and by the count of compactions.
    "AC-6",  # MCB-32: a worker lost after the compaction entry.
    "AC-7",  # MCB-32: over the hard line on the first call.
    "AC-8",  # MCB-32 with MCB-31: not built. A child's instruction is not composed (`core.child`),
    # and a child shares its caller's scripted model, so no script answers the child alone.
)
DATA = ROOT / "tests/acceptance/data/11_context_provision"
TOPIC = "Prompt caching in agent frameworks."
TODOS = [("Read the topic", "completed"), ("Write the report", "pending")]
SHARED = ("instruction_part/ac-brief@1.yaml", "skill/ac-notes@1.yaml")
OWN = (
    "instruction_part/ac-window-style@1.yaml",
    "agent_profile/ac-window-writer@1.yaml",
    "harness_profile/ac-window-harness@1.yaml",
)


def put_items(model: str) -> dict:
    """08's two items, this file's profiles and `model`; returns the model's script."""
    for path in SHARED:
        command("catalog", "put", DATA_08 / "items" / path)
    for path in (*OWN, f"model/{model}@1.yaml"):
        command("catalog", "put", DATA / "items" / path)
    item = yaml.safe_load((DATA / "items/model" / f"{model}@1.yaml").read_bytes())
    return item["body"]["scripts"]["summarize"]


def send(manifest: str) -> str:
    sent = run_dev("send", str(DATA / "manifests" / manifest), "--input", f"topic={TOPIC}")
    assert sent.returncode == 0, (sent.stdout, sent.stderr)
    return json.loads(sent.stdout)["run_id"]


def completed(run: str) -> None:
    watched = run_dev("watch", run, "--timeout", "240")
    assert watched.returncode == 0, (watched.stdout, watched.stderr)


def log(run: str, session: int = 1) -> list[dict]:
    return _entries(None, run, f"summarize/attempt:1/session:{session}", cli=True)


def kind(rows: list[dict], name: str) -> list[dict]:
    return [row for row in rows if row["kind"] == name]


def calls(rows: list[dict], namespace: str = "") -> list[dict]:
    """The session's model calls in step order; `window/<n>` and `window/relay` are summaries."""
    own = [row for row in kind(rows, "model_call") if row["facts"]["namespace"] == namespace]
    return sorted(own, key=lambda row: row["facts"]["step"])


def opened(run: str, row: dict) -> dict:
    return json.loads(_read_body(run, row))


def reply_id(run: str, number: int, session: int = 1) -> str:
    return f"mc:reply:{thread_id(UUID(run), 'summarize', 1, session)}:{number}"


def unit(run: str) -> dict:
    (row,) = command("run", "units", "--run-id", run)["units"]
    return row


def assert_keep_block(text: str, session: int = 1) -> None:
    """Built from the session's state, never from the summary: what is owed, the checklist, the
    inputs and where the session is."""
    block = json.loads(text)
    assert block["owed"] == ["report"]
    assert [(t["content"], t["status"]) for t in block["checklist"]] == TODOS
    assert block["situation"] == {"address": "summarize", "session": session}
    assert [item["binding"] for item in block["inputs"]] == ["topic"]
    assert block["feedback"] is None


def test_ac_4_a_compaction_and_the_rule_that_survives_it():
    """Sent: the low window and `model:ac-window-long@1`. Reply 5 reports 2,900 input tokens, over
    the soft line of 2,800; reply 4's `read_file` result is larger than the tail of 400, so the cut
    is reply 4. Differs from the spec: no `hook:ac-window-watch@1` (08's compaction events give
    HOOK_EVENT_ABSENT), no `checklist` or `addition` entry, `before` and `after` keyed `model`, and
    the sixth call's `history_count` is 6 (summary, keep block, replies 4 and 5 with their
    results), the system message, which holds the standing text, not being a counted message."""
    script = put_items("ac-window-long")
    run = send("ac4.yaml")
    completed(run)
    rows = log(run)
    (compaction,) = kind(rows, "compaction")
    assert compaction["key"] == "compaction:1/1/1" and compaction["state"] == "closed"
    facts = compaction["facts"]
    assert (facts["n"], facts["occupancy"], facts["cut"]) == (1, 2900, reply_id(run, 4))
    assert facts["before"] == {"model": 2900} and 0 < facts["after"]["model"] < 2900
    assert (facts["input_tokens"], facts["output_tokens"]) == (0, 0)
    document = opened(run, compaction)
    assert document["summary"] == script["summaries"]["1"]
    summarized = [str(s["id"]) for s in document["summarized"]]
    kept = [str(s["id"]) for s in document["kept"]]
    assert summarized[0] == "mc:opening:1:1"
    assert [i for i in summarized if i.startswith("mc:reply:")] == [
        reply_id(run, n) for n in (1, 2, 3)
    ]
    assert kept[0] == reply_id(run, 4) and len(kept) == 2
    assert_keep_block(document["block"])
    (summary,) = calls(rows, "window/1")
    assert summary["state"] == "closed" and summary["facts"]["history_count"] == 2
    turns = calls(rows)
    usage = [r["usage"]["input_tokens"] for r in script["replies"]]
    assert [t["facts"]["input_tokens"] for t in turns[:6]] == usage
    assert turns[4]["facts"]["history_count"] == 9  # the opening, four replies, four results
    assert turns[5]["facts"]["history_count"] == 6  # nothing before the cut is sent
    assert all(
        t["facts"]["tokens_by_source"] == {"model": t["facts"]["input_tokens"]} for t in turns
    )
    assert kind(rows, "relay") == []
    (submitted,) = kind(rows, "output_submitted")
    assert submitted["facts"]["name"] == "report"
    note(run, "watch: completed", f"run_entries summarize/attempt:1/session:1: {len(rows)}",
         f"open {compaction['address']}: summary, cut and keep block")  # fmt: skip


def test_ac_5_a_relay_by_the_mode():
    """Sent: the low window, `context.mode: relay` and `model:ac-window-long@1`, with `memory:
    {handoff: none}` so that no memory message joins the next opening. Differs from the spec: no
    hold is needed, because the reply that asked the relay is stored and session 2's first call is
    reply 6; the run completes in session 2, and session 2's opening is followed by the relay
    message rather than ending with `situation.session`."""
    script = put_items("ac-window-long")
    run = send("ac5a.yaml")
    completed(run)
    first, second = log(run, 1), log(run, 2)
    (relay,) = kind(first, "relay")
    assert relay["key"] == "relay:1/1"
    assert relay["facts"].items() >= {"to_session": 2, "reason": "mode", "occupancy": 2900}.items()
    note = opened(run, relay)
    assert note["summary"] == script["summaries"]["relay"]
    assert_keep_block(note["block"])
    assert len(calls(first, "window/relay")) == 1 and kind(first, "compaction") == []
    turns = calls(first)
    assert [t["facts"]["input_tokens"] for t in turns] == [1500, 1700, 1900, 2300, 2900]
    assert all(t["reopened"] == 0 for t in turns)
    (one,), (two,) = kind(first, "session_started"), kind(second, "session_started")
    for name in ("instruction_hash", "tools_hash"):
        assert one["facts"][name] == two["facts"][name], name
    ids = [
        r["facts"]["message_id"] for r in kind(second, "message") if r["facts"]["role"] == "system"
    ]
    assert ids[:1] == ["mc:opening:1:2"] and "mc:relay:1:2" in ids
    (message,) = [r for r in kind(second, "message") if r["facts"]["message_id"] == "mc:relay:1:2"]
    assert _read_body(run, message).decode() == (
        f"Prior session summary\n{note['summary']}\nRetained obligations\n{note['block']}"
    )
    opening = calls(second)[0]["facts"]
    assert (opening["history_count"], opening["history_last"]) == (2, "mc:relay:1:2")
    assert opening["input_tokens"] == 1200
    assert kind(second, "relay") == [] and kind(first, "output_submitted") == []
    (submitted,) = kind(second, "output_submitted")
    assert submitted["facts"]["name"] == "report"


def test_ac_5_b_relay_by_the_count():
    """Sent: the low window and `model:ac-window-three@1`. Replies 5 and 6 compact (n 1 and 2);
    reply 7, at the line again after two compactions, relays with the reason `compactions`, and
    the run completes in session 2. `memory: {handoff: none}` as in AC-5 a."""
    script = put_items("ac-window-three")
    run = send("ac5b.yaml")
    completed(run)
    first, second = log(run, 1), log(run, 2)
    compactions = sorted(kind(first, "compaction"), key=lambda r: r["facts"]["n"])
    assert [r["key"] for r in compactions] == ["compaction:1/1/1", "compaction:1/1/2"]
    assert [r["facts"]["cut"] for r in compactions] == [reply_id(run, 4), reply_id(run, 5)]
    assert opened(run, compactions[1])["summary"] == script["summaries"]["2"]
    (relay,) = kind(first, "relay")
    assert relay["facts"].items() >= {"to_session": 2, "reason": "compactions"}.items()
    assert kind(second, "compaction") == [] and kind(second, "relay") == []
    (submitted,) = kind(second, "output_submitted")
    assert submitted["facts"]["name"] == "report"


def test_ac_6_a_worker_lost_after_the_compaction_entry(tmp_path: Path):
    """Sent: the low window and `model:ac-window-held-twice@1`, the work process started with
    `MC_HOLD_DIR`. At `window` (reply 5, after the `compaction` entry is flushed and before the
    checkpoint holds its mark) the work process is killed and started again; at `sixth` (before
    reply 6) the unit's status is read. Differs from the spec: no `addition` entry; the sixth
    call's `history_count` is 6 (see AC-4); one summary call in all shows the summary was not
    asked again."""
    put_items("ac-window-held-twice")
    hold = f"MC_HOLD_DIR={tmp_path}"
    try:
        restarted = run_dev("restart", "work", "--set", hold)
        assert restarted.returncode == 0, restarted.stderr
        run = send("ac6.yaml")
        _wait_reached(tmp_path / "window.reached")
        assert [r["key"] for r in kind(log(run), "compaction")] == ["compaction:1/1/1"]
        kill_worker("work", read_env())
        assert unit(run)["status"] == "running"
        (tmp_path / "window.release").touch()
        restarted = run_dev("restart", "work", "--set", hold)
        assert restarted.returncode == 0, restarted.stderr
        _wait_reached(tmp_path / "sixth.reached")
        assert unit(run)["status"] == "running"
        (tmp_path / "sixth.release").touch()
        completed(run)
    finally:
        for name in ("window", "sixth"):
            (tmp_path / f"{name}.release").touch()
        run_dev("restart", "work")
    rows = log(run)
    (compaction,) = kind(rows, "compaction")
    assert compaction["facts"]["cut"] == reply_id(run, 4)
    (summary,) = calls(rows, "window/1")
    assert summary["state"] == "closed"
    turns = calls(rows)
    assert turns[4]["facts"]["input_tokens"] == 2900 and turns[4]["reopened"] == 1
    assert turns[5]["facts"]["input_tokens"] == 1200
    assert turns[5]["facts"]["history_count"] == 6  # the window after the restart, with the summary
    (submitted,) = kind(rows, "output_submitted")
    assert submitted["facts"]["name"] == "report"


def test_ac_7_over_the_hard_line_on_the_first_call():
    """Sent: `context.working_window: 10000` and `model:ac-window-big@1`, whose one reply reports
    16,000 input tokens, over the hard line of 8,500 on the session's first call. Differs from the
    spec: the check locks with the warning FORECAST_UNAVAILABLE (no forecast is built)."""
    put_items("ac-window-big")
    composed = command("workflow", "compose", DATA / "manifests/ac7.yaml")
    assert composed["outcome"] == "passed" and composed["check"]["refusals"] == []
    run = send("ac7.yaml")
    deadline = monotonic() + 240
    while unit(run)["settlement"] is None:
        assert monotonic() < deadline, unit(run)
        sleep(1)
    assert unit(run)["settlement"] == "refused"
    rows = log(run)
    (turn,) = calls(rows)
    assert turn["facts"]["input_tokens"] == 16000
    (fault,) = kind(rows, "fault")
    assert (
        fault["facts"].items()
        >= {
            "kind": "refused",
            "code": "WINDOW_EXHAUSTED",
            "reason": "first_call",
        }.items()
    )
    assert kind(rows, "compaction") == [] and kind(rows, "relay") == []
