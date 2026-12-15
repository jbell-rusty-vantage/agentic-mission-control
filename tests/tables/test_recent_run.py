"""Status windows are authorized through the same cut as the live watcher."""

import json
from datetime import timedelta
from functools import partial
from uuid import UUID, uuid4

import httpx
import pytest
from tests.tables.test_submitter_subscription import page
from tools.record import recent_run, watch_run

from mission_control.adapters.local.missionctl_profile import MissionctlProfile
from mission_control.application.record.record_stream import SubscriptionRequest, describe_page
from mission_control.domain.engine.canonical_json import hash_canonical
from mission_control.domain.record import run_events

START = recent_run.timestamp("2026-12-14T03:04:05Z")
END = START + timedelta(minutes=2)
RUN = str(uuid4())
PROFILE = MissionctlProfile("http://fixture", "token", "agent")


def frame(offset, *events):
    raw = page(offset, *events)
    req = SubscriptionRequest(UUID(RUN), run_events.PROTOCOL, detail="status", heads=("outline",))
    return describe_page(raw, req, submitter=True)


def adjust(item, at, address):
    item["at"] = at.isoformat()
    item["payload"]["address"] = address
    item["digest"] = hash_canonical({k: item[k] for k in ("id", "at", "kind", "payload")})


def serve(monkeypatch, *responses):
    queue = iter(responses)
    requests = []

    def reply(request):
        requests.append(json.loads(request.content))
        result = next(queue)
        if isinstance(result, int):
            return httpx.Response(result)
        return httpx.Response(200, json={"reply": {"receipt": result}})

    monkeypatch.setattr(
        watch_run.httpx,
        "AsyncClient",
        partial(httpx.AsyncClient, transport=httpx.MockTransport(reply)),
    )
    monkeypatch.setattr(recent_run, "observe", lambda *_: {"status": "pending", "units": []})
    return requests


async def test_paginated_late_event_and_boundaries(monkeypatch):
    a = frame(0, "stage.ready", "stage.admitted")
    b = frame(2, "stage.accepted", "stage.waiting", "request.opened")
    a.update(more=True, cut_cursor=b["cursor"])
    adjust(a["items"][0], START, "lanes/a")
    adjust(a["items"][1], END, "lanes/a")
    adjust(b["items"][0], START + timedelta(seconds=60), "lanes/a")
    adjust(b["items"][1], START + timedelta(seconds=20), "lanes/b")
    adjust(b["items"][2], START, "lanes2")
    requests = serve(monkeypatch, a, b)
    result = await recent_run.inspect_window(PROFILE, RUN, START, END, stage="lanes", limit=2)
    assert (result["matches"], result["omitted"]) == (3, 1)
    assert [item["seq"] for item in result["events"]] == [3, 4]
    assert requests[1]["through"] == b["cursor"]
    assert requests[1]["cursor"] == a["cursor"]
    assert result["current_separate_read"]["status"] == "pending"


async def test_quiet_and_filtered(monkeypatch):
    serve(monkeypatch, frame(0, "stage.ready"))
    result = await recent_run.inspect_window(PROFILE, RUN, START, END, kinds=("stage.failed",))
    assert result["matches"] == 0 and result["through_seq"] == 1
    serve(monkeypatch, frame(0))
    result = await recent_run.inspect_window(PROFILE, RUN, START, END)
    assert result["matches"] == result["through_seq"] == 0


@pytest.mark.parametrize("problem", ["expired", "changed", "revoked", "other", "repeated", "short"])
async def test_cache_never_displayed_without_continuity(monkeypatch, tmp_path, capsys, problem):
    cache = tmp_path / "watch.jsonl"
    first = frame(0, "launch.waiting")
    if problem == "other":
        first["run_id"] = str(uuid4())
    cache.write_text(json.dumps(first) + ("\n" if problem != "short" else ""))
    response = {
        "expired": {"state": "gap"},
        "changed": dict(frame(1), scope="a" * 64),
        "revoked": 403,
        "other": frame(1),
        "repeated": first,
        "short": frame(1),
    }[problem]
    serve(monkeypatch, response)
    with pytest.raises(watch_run.WatchError):
        await recent_run.inspect_window(PROFILE, RUN, START, END, cache=cache)
    assert not capsys.readouterr().out


async def test_disconnect_recovery_read_only(monkeypatch, tmp_path):
    cache = tmp_path / "watch.jsonl"
    first = frame(0, "launch.waiting")
    cache.write_text(json.dumps(first) + "\n")
    before = cache.read_bytes()
    calls = serve(monkeypatch, frame(1, "launch.decided"))
    result = await recent_run.inspect_window(PROFILE, RUN, START, END, cache=cache)
    assert calls[0]["cursor"] == first["cursor"] and calls[0]["start"] == "resume"
    assert result["matches"] == 2 and result["cached_through_seq"] == 1
    assert cache.read_bytes() == before


async def test_bound_and_drift_refuse(monkeypatch):
    first = dict(frame(0, "stage.ready"), more=True, cut_cursor=str(uuid4()))
    serve(monkeypatch, first, frame(1, "stage.admitted"))
    with pytest.raises(watch_run.WatchError, match="cut changed"):
        await recent_run.inspect_window(PROFILE, RUN, START, END)
    monkeypatch.setattr(recent_run, "MAX_PAGES", 1)
    serve(monkeypatch, first)
    with pytest.raises(watch_run.WatchError, match="incomplete"):
        await recent_run.inspect_window(PROFILE, RUN, START, END)
