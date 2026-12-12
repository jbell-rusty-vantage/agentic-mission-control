"""Defect: a paid proof can retain its cost while losing its readable interaction."""

import json
from pathlib import Path

import pytest
from tools.record.paid_transcript import RETIRED, export_transcript, read_call_log, renamed

EVIDENCE = Path(__file__).resolve().parents[2] / "evidence"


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
