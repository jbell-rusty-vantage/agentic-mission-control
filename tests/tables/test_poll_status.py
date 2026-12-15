"""Prove the retained status observer only saves complete, authorized observations."""

import json
from functools import partial
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from tools.record import poll_status


def unit(address: str, status: str) -> dict:
    return {
        "address": address,
        "attempt": 1,
        "status": status,
        "held": status == "waiting",
        "wait_reason": "person" if status == "waiting" else None,
        "wait_detail": "private",
        "reason_detail": "private",
        "product_hash": "private",
    }


def test_status_poll_pages_resumes_and_refuses(tmp_path: Path, monkeypatch, capsys) -> None:
    run = str(uuid4())
    profile = tmp_path / "agent.json"
    profile.write_text(
        json.dumps({"server": "http://fixture", "kind": "agent", "token": "credential"})
    )
    log = tmp_path / "status.jsonl"
    paths = []
    status = "waiting"

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer credential"
        path = request.url.path
        paths.append(path)
        fields = json.loads(request.content)
        assert fields["run_id"] == run
        if path == "/v1/reads/run_show":
            ended = status == "accepted"
            result = {
                "status": "ended" if ended else "active",
                "result": "completed" if ended else None,
                "accepted": True if ended else None,
                "units": {"accepted": 2} if ended else {"accepted": 1, "waiting": 1},
                "position": 987,
                "publications": ["private"],
            }
        else:
            assert path == "/v1/reads/run_units"
            if status == "denied":
                return httpx.Response(403, json={"refusals": ["private"]})
            if "after" not in fields:
                result = {
                    "units": [unit("first", "accepted")],
                    "page": {"more": True, "next": "first", "returned": 1},
                }
            else:
                assert fields["after"] == "first"
                result = {
                    "units": [unit("second", status)],
                    "page": {"more": False, "next": None, "returned": 1},
                }
        return httpx.Response(200, json={"reply": {"run_id": run, **result}})

    transport = httpx.MockTransport(respond)
    monkeypatch.setattr(poll_status.httpx, "Client", partial(httpx.Client, transport=transport))
    poll_status.poll(profile, run, log, once=True)
    assert paths == ["/v1/reads/run_show", "/v1/reads/run_units", "/v1/reads/run_units"]
    assert "ATTENTION second attempt 1 waiting person held" in capsys.readouterr().out
    poll_status.poll(profile, run, log, once=True)
    assert len(log.read_text().splitlines()) == 1
    status = "accepted"
    poll_status.poll(profile, run, log, once=False)
    output = capsys.readouterr().out
    assert (
        "waiting -> accepted" in output and "ATTENTION run ended completed accepted=True" in output
    )
    content = log.read_text()
    assert len(content.splitlines()) == 2
    assert all(word not in content for word in ("position", "credential", "private", "cursor"))
    status = "denied"
    with pytest.raises(poll_status.ObservationError, match="HTTP 403"):
        poll_status.poll(profile, run, log, once=True)
    with pytest.raises(poll_status.ObservationError, match="unrelated"):
        poll_status.poll(profile, str(uuid4()), log, once=True)
    assert log.read_text() == content


def test_partial_or_inconsistent_unit_pages_cannot_be_observations(monkeypatch) -> None:
    def replay(*responses):
        pages = iter(responses)
        monkeypatch.setattr(poll_status, "read", lambda *args, **kwargs: next(pages))

    summary = {"status": "active", "units": {"ready": 1}}
    page = {"units": [unit("review", "running")], "page": {"returned": 1, "more": False}}
    with httpx.Client() as client:
        replay(summary, page)
        assert poll_status.observe(client, str(uuid4())) is None
        replay(summary, {**page, "page": {"returned": 1, "more": True, "next": "elsewhere"}})
        with pytest.raises(poll_status.ObservationError, match="continuation"):
            poll_status.observe(client, str(uuid4()))
