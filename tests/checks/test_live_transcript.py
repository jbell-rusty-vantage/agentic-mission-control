"""Defect: a partial transcript loses a tool close or leaks restricted data."""

import hashlib
import json
from types import SimpleNamespace

import httpx
import pytest
from tools.dev.runs import Client, Disconnected, NotReady, Refused, WatchReads, watch
from tools.record.paid_transcript import body_text, export_transcript
from tools.record.run_timeline import Timeline


def test_text_controls_are_escaped_after_verification():
    raw = "about 15\0 more tokens\n\x1b[31m"
    body = {
        "hash": "sha256:" + hashlib.sha256(raw.encode()).hexdigest(),
        "state": "present",
        "media_type": "text/plain",
        "size": len(raw),
    }
    row = {"body": body, "kind": "message", "address": "run/entry:1"}

    def page(op, request):
        return {**body, "text": raw, "redacted": False, "next": None}

    text = body_text(page, "run", row)
    assert "\x00" not in text and "\x1b" not in text
    assert "Escaped 2" in text and r"15\u0000" in text and r"\u001b" in text


def test_delivery_index_keeps_exact_source_separate_from_selection():
    doc = {
        "plan": "sealed",
        "recipient": {
            "run": "run",
            "address": "fan/item:a/read",
            "attempt": 2,
            "session": 1,
            "thread": "private-thread",
            "tenant": "private-tenant",
        },
        "item": {
            "binding": "fact",
            "source": "write",
            "output": "report",
            "placement": "inline",
            "size": 6,
            "hash": "selected",
            "source_hash": "original",
            "revision_id": "rev7",
            "select": "/value",
        },
    }
    row = {
        "kind": "plan_delivered",
        "position": 8,
        "address": "fan/item:a/read/attempt:2/session:1/entry:2",
    }

    def render():
        raw = json.dumps(doc)
        row["body"] = {
            "state": "present",
            "hash": "sha256:" + hashlib.sha256(raw.encode()).hexdigest(),
            "media_type": "application/json",
            "size": len(raw),
        }

        def page(op, request):
            return {**row["body"], "text": raw, "redacted": False, "next": None}

        return body_text(page, "run", row, transfers=transfers)

    transfers = []
    text = render()
    assert "private-" not in text and "rev7" in text
    assert len(transfers) == 1 and transfers[0]["source_hash"] == "original"
    assert transfers[0]["delivered_hash"] == "selected" and transfers[0]["select"] == "/value"
    doc["recipient"]["attempt"] = 1
    with pytest.raises(ValueError, match="different session"):
        render()
    doc["recipient"]["run"] = "elsewhere"
    with pytest.raises(ValueError, match="different run"):
        render()
    assert len(transfers) == 1


class Record:
    """Two views of the same public entry, before and after it closes."""

    def __init__(self):
        self.ended = False
        self.override = {}
        self.opens = 0

    def call(self, operation, fields):
        return self.read(operation, fields)

    def read(self, operation, fields):
        assert fields["run_id"] == "run"
        if operation == "run_show":
            return {
                "run_id": "run",
                "position": 21 if self.ended else 12,
                "workflow_id": "work",
                "status": "ended" if self.ended else "active",
                "units": {},
                "waiting": {},
                "result": "completed" if self.ended else None,
                "accepted": self.ended,
                "started_at": "start",
                "ended_at": "end" if self.ended else None,
            }
        if operation == "run_units":
            return {"run_id": "run", "units": [], "page": {"next": None}}
        if operation == "run_entries":
            row = {
                "position": 11,
                "address": "scan/attempt:2/session:1/entry:3",
                "state": "closed" if self.ended else "open",
                "facts": {"tool": "search"},
                "kind": "tool_call",
                "filled_in": False,
                "reopened": 0,
                "abandoned_reason": None,
                "body": {"state": "present", "hash": "pinned", "size": 43} if self.ended else None,
            }
            return {"run_id": "run", "entries": [row | self.override], "next": None}
        assert operation == "run_entry"
        self.opens += 1
        return {
            "run_id": "run",
            "address": fields["address"],
            "state": "present",
            "hash": "pinned",
            "size": 10,
            "media_type": "text/plain",
            "next": None,
            "text": "[redacted]",
            "redacted": True,
            "offset": 0,
        }


def test_watch_reconciles_early_entry_on_close(tmp_path, monkeypatch):
    record = Record()
    path = tmp_path / "live.md"

    def advance(_):
        text = path.read_text(encoding="utf-8")
        assert "Interim" in text and "search" in text and "open" in text
        assert not record.ended
        record.ended = True

    monkeypatch.setattr("tools.dev.runs.time.sleep", advance)
    assert watch(record, "run", 100, 1, path) == 0
    text = path.read_text(encoding="utf-8")
    assert text.count("scan/attempt:2/session:1/entry:3") == 1
    assert "closed" in text and "[redacted]" in text and "Interim" not in text
    assert "through the read · 21" in text
    assert record.opens == 1


def test_retry_the_interrupted_body_only(tmp_path, monkeypatch):
    record = Record()
    record.ended = True
    read = record.read
    calls, sleeps = [], []

    def interrupted(operation, fields):
        calls.append((operation, fields))
        if operation == "run_entry" and not sleeps:
            raise Disconnected
        return read(operation, fields)

    record.read = interrupted
    monkeypatch.setattr("tools.dev.runs.time.sleep", sleeps.append)
    path = tmp_path / "live.md"
    assert watch(record, "run", 100, 1, path) == 0
    assert sleeps == [0.5]
    body = [x for x in calls if x[0] == "run_entry"]
    assert len(body) == 2 and body[0] == body[1]
    assert sum(op == "run_entries" for op, _ in calls) == 1
    assert "[redacted]" in path.read_text(encoding="utf-8")


def test_watch_retry_preserves_deadline_and_refusals(monkeypatch):
    record = Record()
    record.modes = {"run_show": "read", "launch_start": "act"}
    elapsed = []
    monkeypatch.setattr("tools.dev.runs.time.sleep", elapsed.append)
    monkeypatch.setattr("tools.dev.runs.time.monotonic", lambda: sum(elapsed))
    reads = WatchReads(record, 2)

    def interrupt(operation, fields):
        raise Disconnected

    def refuse(operation, fields):
        raise Refused("denied")

    with pytest.raises(NotReady, match="not a watch read"):
        reads.read("launch_start", {})
    record.read = refuse
    with pytest.raises(Refused):
        reads.read("run_show", {})
    assert not elapsed
    record.read = interrupt
    with pytest.raises(Disconnected):
        reads.read("run_show", {})
    assert elapsed == [0.5, 1]


@pytest.mark.parametrize(
    ("code", "mode", "body", "expected"),
    [
        (503, "read", "starting", Disconnected),
        (502, "read", "{}", Disconnected),
        (504, "read", "gateway timeout", Disconnected),
        (503, "read", '{"refusals":[{"code":"UNAVAILABLE"}]}', Refused),
        (503, "act", "starting", Refused),
        (403, "read", "forbidden", Refused),
        (429, "read", "rate limit", Refused),
    ],
)
def test_only_temporary_gateway_failures_on_reads_can_reconnect(code, mode, body, expected):
    response = httpx.Response(code, text=body)
    client = SimpleNamespace(
        modes={"test": mode}, http=SimpleNamespace(post=lambda *args, **kwargs: response)
    )
    with pytest.raises(expected):
        Client.call(client, "test", {})


@pytest.mark.parametrize(
    "override",
    [
        {"kind": "reasoning"},
        {"data_class": "restricted"},
        {"terms": {}},
        {"body": {"state": "present", "hash": "changed"}},
    ],
)
def test_failed_refresh_preserves_previous_record(tmp_path, override):
    record = Record()
    path = tmp_path / "live.md"
    export_transcript(record.read, "run", "First", path)
    prior = path.read_bytes()
    record.ended = True
    record.override = override
    with pytest.raises(ValueError):
        export_transcript(record.read, "run", "Second", path)
    assert path.read_bytes() == prior
    assert record.opens == int("body" in override)


def test_advancing_read_is_identified_as_interim(tmp_path):
    record = Record()
    view = record.read("run_show", {"run_id": "run"})
    record.ended = True
    path = tmp_path / "live.md"
    export_transcript(record.read, "run", "First", path, overview=view)
    assert "advanced to position 21" in path.read_text(encoding="utf-8")


def test_timeline_resumes_even_when_snapshot_is_too_wide():
    timeline = Timeline("run")
    pages = [
        (None, {"state": "narrow_prefix", "history_cursor": "origin"}),
        (
            "origin",
            {
                "cursor": "next",
                "items": [
                    {
                        "type": "event",
                        "kind": "command.accepted",
                        "position": 1,
                        "command": "pause",
                    },
                    {"type": "entry.opened", "position": 3},
                ],
                "high_water": 6,
                "more": True,
            },
        ),
        (
            "next",
            {
                "cursor": "closed",
                "items": [
                    {"type": "entry.closed", "position": 6},
                ],
                "high_water": 7,
                "more": True,
            },
        ),
        (
            "closed",
            {
                "cursor": "end",
                "items": [
                    {"type": "event", "kind": "run.ended", "position": 7},
                ],
                "high_water": 7,
                "more": False,
            },
        ),
        ("end", {"cursor": "end", "items": [], "high_water": 7, "more": False}),
    ]

    def read(operation, fields):
        expected, reply = pages.pop(0)
        assert fields.get("cursor") == expected
        assert operation == "run_feed"
        return {"receipt": {"run_id": "run", "prefix": "", "state": "changes", **reply}}

    assert timeline.refresh(read).through == 6
    assert timeline.refresh(read).through == 7
    assert timeline.refresh(read).through == 7
    assert timeline.transitions == 2
    assert [p for p, _ in timeline.events] == [1, 7]
    assert "pause" in "".join(timeline.lines())
    assert not pages


@pytest.mark.parametrize(
    "reply",
    [
        {"run_id": "other"},
        {"prefix": "sibling"},
        {"state": "unknown_cursor"},
        {"high_water": 1},
        {"more": True},
        {"items": [{"position": 2, "type": "entry.closed"}]},
        {"items": [{"position": 5, "type": "entry.opened"}]},
    ],
)
def test_refuse_wrong_scope_or_inconsistent_watermark(reply):
    timeline = Timeline("run", cursor="here", through=2)
    page = {
        "state": "changes",
        "prefix": "",
        "run_id": "run",
        "cursor": "there",
        "high_water": 4,
        "more": False,
        "items": [],
        **reply,
    }
    with pytest.raises(ValueError):
        timeline.refresh(lambda *_: {"receipt": page})
    assert timeline.through == 2 and timeline.cursor == "here"


def test_utf8_page_integrity_checks_returned_bytes_and_offsets():
    content = "Δa".encode()
    pointer = {
        "state": "present",
        "media_type": "text/plain",
        "size": len(content),
        "hash": "sha256:" + hashlib.sha256(content).hexdigest(),
    }
    row = {"address": "a", "body": pointer, "kind": "message"}
    first = {**pointer, "text": "Δ", "redacted": False, "next": 2}
    last = {**pointer, "text": "a", "redacted": False, "next": None}

    def read(operation, fields):
        return last if fields["offset"] else first

    assert "Δa" in body_text(read, "run", row)
    first["next"] = 1
    with pytest.raises(ValueError, match="skipped"):
        body_text(read, "run", row)
    first["next"] = 2
    last["text"] = "b"
    with pytest.raises(ValueError, match="bytes differ"):
        body_text(read, "run", row)
