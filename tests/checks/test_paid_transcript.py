"""Defect: a paid proof can retain its cost while losing its readable interaction."""

import json
from pathlib import Path

import pytest
from tools.record.paid_transcript import export_transcript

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
        if operation == "show_run":
            return {
                "run_id": run_id,
                "workflow_id": "workflow",
                "status": "running",
                "accepted": None,
                "result": None,
                "ended_at": None,
            }
        if operation == "list_units":
            return {"next": None, "units": []}
        if operation == "list_entries":
            first = fields["after"] is None
            assert first or fields["after"] == 8
            row = dict(
                base,
                address=f"a/entry:{1 if first else 2}",
                position=8 if first else 17,
                body={"state": "present" if first else "expired"},
            )
            return {"next": 8 if first else None, "entries": [row]}
        assert operation == "open" and fields["address"] == "a/entry:1"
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
