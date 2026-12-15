"""Defect: a paid proof can retain its cost while losing its readable interaction."""

import json
from hashlib import sha256
from pathlib import Path

import pytest
from tools.record.paid_transcript import (
    RETIRED,
    describe,
    export_transcript,
    read_call_log,
    renamed,
)

EVIDENCE = Path(__file__).resolve().parents[2] / "evidence"


def test_workspace_export_does_not_trust_remote_paths_or_different_bytes(tmp_path):
    from types import SimpleNamespace

    from tools.dev.runs import Refused, export_workspace_file

    body = {"hash": "sha256:" + sha256(b"ok").hexdigest(), "size": 2, "media_type": "text/plain"}
    row = {
        "address": "scan/attempt:1/session:1/entry:8",
        "facts": {**body, "status": "saved", "path": "/workspace/../../outside.cmd"},
        "body": body,
    }
    reply = {"state": "present", "text": "ok", "next": None}
    client = SimpleNamespace(read=lambda *args: reply)
    exported = export_workspace_file(client, "test", tmp_path, row)
    path = tmp_path / exported["file"]
    assert path.parent == tmp_path / "workspace" and path.suffix == ".txt"
    assert exported["path"] == row["facts"]["path"] and path.read_bytes() == b"ok"
    reply["text"] = "no"
    with pytest.raises(Refused):
        export_workspace_file(client, "test", tmp_path, row)
    assert path.read_bytes() == b"ok"


def test_artifact_name_stays_inside_markdown_code():
    facts = {"path": "/workspace/`[link](here)`", "hash": "hash", "size": 2, "status": "saved"}
    assert "`` /workspace/`[link](here)` ``" in describe({"kind": "artifact", "facts": facts})


def test_paired_exports_cover_named_exchanges_shell_artifacts_and_real_gaps(tmp_path):
    """Both formats share the public pages, including missing and redacted bodies."""
    from tools.dev.runs import check_evidence

    path = tmp_path / "transcript.md"
    records = path.with_suffix(".jsonl")
    rows = []
    bodies = {}

    def append(kind, facts, text=None, *, child=False):
        position = len(rows) + 1
        prefix = "scan/attempt:1/session:1" + ("/sub:reader" if child else "")
        address = f"{prefix}/entry:{position}"
        body = None
        if text is not None:
            body = {
                "state": "present",
                "hash": "sha256:" + sha256(text.encode()).hexdigest(),
                "size": len(text.encode()),
                "media_type": "application/json",
            }
            bodies[address] = text, body
        rows.append(
            {
                "kind": kind,
                "position": position,
                "state": "closed",
                "facts": facts,
                "body": body,
                "filled_in": False,
                "reopened": 0,
                "abandoned_reason": None,
                "address": address,
            }
        )

    append(
        "subagent_call",
        {"call_id": "task", "tool": "task"},
        '{"arguments":"Read","result":"Résumé"}',
    )
    append(
        "shell",
        {"call_id": "cmd", "exit_code": 0, "truncated": False, "sandbox": "private-box"},
        '{"command":"pwd","output":"[redacted]"}',
        child=True,
    )
    append("tool_call", {"tool": "subagent_spawn"}, '{"objective":"Find sources"}')
    append("tool_call", {"tool": "subagent_wait"}, '{"text":"Returned sources"}')
    append("message", {"role": "agent"}, child=True)
    append("point", {"handle": {"thread_id": "private-handle"}})
    append("skill_loaded", {"skill": "skill:example@1", "call_id": "read"}, child=True)
    append(
        "artifact",
        {"path": "/workspace/readers/report", "size": 6, "hash": "source-hash", "status": "saved"},
        "private-file",
    )
    append("session_ended", {"gap_count": 1, "gap": ["tool_call:lost"]})

    def read(operation, fields):
        if operation == "run_show":
            return {
                "run_id": "run",
                "workflow_id": "work",
                "status": "running",
                "result": None,
                "accepted": None,
                "ended_at": None,
            }
        if operation == "run_units":
            return {"units": [], "next": None}
        if operation == "run_entries":
            offset = fields["after"] or 0
            return {
                "entries": rows[offset : offset + 2],
                "next": offset + 2 if offset + 2 < len(rows) else None,
            }
        assert operation == "run_entry" and fields["address"] != rows[7]["address"]
        text, body = bodies[fields["address"]]
        offset = fields["offset"]
        first = offset == 0
        return {
            **body,
            "offset": offset,
            "text": text[:5] if first else text[5:],
            "next": 5 if first else None,
            "redacted": "[redacted]" in text,
        }

    export_transcript(read, "run", "Test", path, jsonl=True)
    markdown = path.read_text(encoding="utf-8")
    lines = records.read_text(encoding="utf-8")
    for text in (markdown, lines):
        assert all(
            part in text
            for part in (
                "Résumé",
                "[redacted]",
                "pwd",
                "Find sources",
                "Returned sources",
                "skill:example@1",
                "tool_call:lost",
                "/workspace/readers/report",
                "source-hash",
                rows[7]["address"],
            )
        )
        assert "private-" not in text
    assert "No body recorded" in markdown
    parsed = [json.loads(line) for line in lines.splitlines()]
    assert [row["position"] for row in parsed] == list(range(1, len(rows) + 1))
    assert parsed[1]["body"]["redacted"] and parsed[4]["body"]["state"] == "missing"
    assert parsed[0]["body"]["text"] == bodies[rows[0]["address"]][0]
    rows[-1]["kind"] = "reasoning"
    with pytest.raises(ValueError, match="Restricted entry"):
        export_transcript(read, "run", "Test", path, jsonl=True)
    assert path.read_text(encoding="utf-8") == markdown
    assert records.read_text(encoding="utf-8") == lines
    receipt = {
        "outputs": [],
        "transcript_jsonl_hash": "sha256:" + sha256(records.read_bytes()).hexdigest(),
    }
    (tmp_path / "receipt.json").write_text(json.dumps(receipt), encoding="utf-8")
    assert check_evidence(tmp_path) == []
    records.write_bytes(b"tampered")
    assert "transcript.jsonl" in check_evidence(tmp_path)[0]


def test_published_paid_receipts_point_to_their_ledger_transcripts():
    receipts = sorted(EVIDENCE.glob("step-*/paid-*.json"))
    assert receipts
    index = (EVIDENCE / "paid-runs" / "README.md").read_text(encoding="utf-8")
    for path in receipts:
        receipt = json.loads(path.read_bytes())
        run_id = receipt["run"]["run_id"]
        assert f"/transcripts/{run_id}.md" in index
        assert f"](../{path.parent.name}/{path.name})" in index


def test_export_pages_small_interim_run_and_preserves_previous_copy(tmp_path):
    destination = tmp_path / "transcript.md"
    run_id = "fixture"
    base = {
        "kind": "message",
        "state": "closed",
        "filled_in": False,
        "reopened": 0,
        "abandoned_reason": None,
        "facts": {"role": "agent"},
    }

    def read(operation, fields):
        assert fields["run_id"] == run_id
        if operation == "run_show":
            return {
                "run_id": run_id,
                "workflow_id": "workflow",
                "status": "running",
                "accepted": None,
                "result": None,
                "ended_at": None,
            }
        if operation == "run_units":
            return {"units": [], "page": {"next": None, "returned": 0, "more": False}}
        if operation == "run_entries":
            first = fields["after"] is None
            assert first or fields["after"] == 8
            row = dict(
                base,
                address=f"a/entry:{1 if first else 2}",
                position=8 if first else 17,
                body={"state": "present" if first else "expired"},
            )
            return {"next": 8 if first else None, "entries": [row]}
        assert operation == "run_entry" and fields["address"] == "a/entry:1"
        first = fields["offset"] == 0
        assert first or fields["offset"] == 3
        return {
            "text": "one" if first else " two",
            "redacted": True,
            "state": "present",
            "media_type": "text/plain",
            "next": 3 if first else None,
        }

    export_transcript(read, run_id, "Small proof", destination)
    previous = destination.read_text(encoding="utf-8")
    assert all(text in previous for text in ("Interim read", "one two", "redacted", "Body expired"))
    with pytest.raises(ValueError, match="Run ID"):
        export_transcript(read, run_id, "Other proof", destination, {"run": {"run_id": "other"}})
    assert destination.read_text(encoding="utf-8") == previous


def test_call_log_reads_retired_and_current_names(tmp_path):
    table = tmp_path / "retired-operations.toml"
    table.write_text(
        '[[renamed]]\nold = "check"\nnew = "workflow_compose"\n'
        '[[renamed]]\nold = "list_units"\nnew = "run_units"\n',
        encoding="utf-8",
    )
    log = tmp_path / "call-log.jsonl"
    log.write_text(
        '{"n": 1, "operation": "check"}\n\n{"n": 2, "operation": "run_units"}\n'
        '{"n": 3, "operation": "list_units"}\n',
        encoding="utf-8",
    )
    calls = list(read_call_log(log, table))
    assert [call["operation"] for call in calls] == ["workflow_compose", "run_units", "run_units"]
    assert [call.get("logged_as") for call in calls] == ["check", None, "list_units"]
    with pytest.raises(ValueError, match="retired operation names"):
        renamed(tmp_path / "missing.toml")


def test_retired_names_cover_the_paid_call_logs():
    current = renamed(RETIRED)
    assert current["check"] == current["compose"] == "workflow_compose"
    logged = {
        call["logged_as"]
        for path in (EVIDENCE / "paid-runs").rglob("call-log.jsonl")
        for call in read_call_log(path)
        if "logged_as" in call
    }
    assert {"show_run", "list_units", "list_entries", "open"} <= logged
