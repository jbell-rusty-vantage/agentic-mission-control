"""Exercise the watcher through both binders with fake credentials and storage, offline."""

import asyncio
from dataclasses import replace
from functools import partial
from pathlib import Path
from unittest.mock import AsyncMock, Mock
from uuid import UUID, uuid4

import httpx
import pytest
from starlette.applications import Starlette
from tests.support.bound_operations import bind_table_operations
from tools.record import watch_run as watcher

from mission_control.adapters.local.missionctl_profile import MissionctlProfile
from mission_control.application.edge.edge_codes import edge_code_facts
from mission_control.application.edge.operation_dispatcher import OperationDispatcher
from mission_control.application.edge.scoped_principal_grants import ScopedPrincipalGrants
from mission_control.application.record.record_stream import (
    SubscriptionRequest,
    describe_page,
    selection,
)
from mission_control.application.refusals import RefusalFactory
from mission_control.application.run.run_reader import RunReader
from mission_control.application.run.run_surface import RUN_SUBSCRIPTION
from mission_control.domain.engine.compiler import release_registries
from mission_control.domain.record import run_events as events
from mission_control.domain.surface.edge_types import (
    Actor,
    CallContext,
    Presented,
    PrincipalId,
    TenantId,
)
from mission_control.interfaces.http.api_binder import ApiBinder
from mission_control.interfaces.socketio.socketio_binder import SocketIoBinder


def caller() -> CallContext:
    """A scoped agent representing the workflow owner."""
    return CallContext(
        TenantId(uuid4()),
        "lab",
        PrincipalId(uuid4()),
        (Actor(PrincipalId(uuid4()), "agent"),),
        {"grant": "scoped", "operations": [RUN_SUBSCRIPTION.name]},
        "request",
        "api",
        None,
    )


def test_submitter_cannot_select_record_or_borrow_owner() -> None:
    call = caller()
    ask = SubscriptionRequest(uuid4(), events.PROTOCOL, detail="status")
    view = selection(call, ask)
    assert view and view["policy"] == events.SUBMITTER_POLICY
    assert call.record_reader != call.subject
    assert view["actors"] == [str(call.record_reader)] and view["subject"] == str(call.subject)
    assert selection(call, replace(ask, detail="activity")) is None
    for kind in ("entry.closed", "output.edited", "command.accepted", "subagent.report"):
        assert selection(call, replace(ask, kinds=(kind,))) is None
    assert selection(replace(call, authority={"grant": "owner"}), ask) is None
    owner = replace(call, actor_chain=(Actor(call.subject, "person"),))
    assert selection(owner, ask)["policy"] == events.POLICY


def page(after: int, *kinds: str) -> dict:
    """Supply the port's JSON shape before the reader attaches canonical digests."""
    items = [
        {
            "seq": number,
            "kind": kind,
            "id": f"{number:064x}",
            "at": "2026-12-14T03:04:05Z",
            "payload": {"address": "review", "attempt": 1},
        }
        for number, kind in enumerate(kinds, after + 1)
    ]
    cursor = str(UUID(int=after + len(items)))
    return {
        "state": "changes",
        "from": after,
        "to": after + len(items),
        "scope": "f" * 64,
        "items": items,
        "cursor": cursor,
        "cut_cursor": cursor,
        "more": False,
    }


def test_submitter_projection_rejects_record_and_unexpected_payload() -> None:
    request = SubscriptionRequest(uuid4(), events.PROTOCOL, detail="status")
    raw = page(0, "stage.ready")
    raw["items"][0]["payload"]["body"] = "hidden"
    for invalid in (raw, page(0, "entry.closed"), page(0, "command.applied")):
        result = describe_page(invalid, request, submitter=True)
        assert result["state"] == "gap" and "items" not in result


def bind_reader(call: CallContext):
    """Connect the real service to a replaceable verifier and record port."""
    verifier, storage = AsyncMock(), AsyncMock()
    verifier.verify.return_value = call
    reader = RunReader(Mock(), storage, RefusalFactory(release_registries()))
    operations = bind_table_operations(
        [(RUN_SUBSCRIPTION, "run", None, reader.read_subscription)], "dev", edge_code_facts()
    )
    dispatcher = OperationDispatcher(operations, verifier, {}, (ScopedPrincipalGrants(),))
    return dispatcher, operations, verifier, storage


async def test_missing_operation_and_unavailable_run() -> None:
    call, run = caller(), uuid4()
    dispatcher, _, verifier, storage = bind_reader(call)
    fields = {**watcher.SELECTION, "run_id": str(run), "start": "history"}
    presented = Presented("profile", "api", None, None)
    verifier.verify.return_value = replace(call, authority={"grant": "scoped", "operations": []})
    denied = await dispatcher.dispatch(RUN_SUBSCRIPTION.name, "read", presented, fields, None)
    assert denied.refusals[0].code == "KIND_NOT_ALLOWED"
    storage.subscription_page.assert_not_awaited()
    verifier.verify.return_value = call
    storage.subscription_page.return_value = {"state": "unavailable"}
    denied = await dispatcher.dispatch(RUN_SUBSCRIPTION.name, "read", presented, fields, None)
    assert denied.refusals[0].code == "TARGET_UNAVAILABLE"


@pytest.mark.parametrize("revoke_before_send", [False, True])
async def test_socket_refuses_other_run_or_lost_grant(revoke_before_send: bool) -> None:
    """A rejected read or revoked permission emits only the generic gap."""
    call = caller()
    dispatcher, _, verifier, storage = bind_reader(call)
    binder = SocketIoBinder(dispatcher)
    binder.server = AsyncMock()
    await binder.connect("client", {}, {"token": "scoped"})
    binder.server.get_session.return_value = binder.server.save_session.await_args.args[1]
    if revoke_before_send:
        storage.subscription_page.return_value = page(0, "launch.waiting")
        verifier.verify.side_effect = [
            call,
            replace(call, authority={"grant": "scoped", "operations": []}),
        ]
    else:
        storage.subscription_page.return_value = {"state": "unavailable"}
    request = {**watcher.SELECTION, "run_id": str(uuid4()), "start": "history"}
    binding = await binder.subscribe("client", request)
    await asyncio.wait_for(binder.feeds["client"], 2)
    binder.server.call.assert_not_awaited()
    binder.server.emit.assert_awaited_once_with(
        "gap",
        {
            "protocol": events.PROTOCOL,
            "subscription": binding["subscription"],
            "generation": binding["generation"],
            "reason": "unavailable",
        },
        to="client",
    )
    assert not binder.readers


async def test_replay_and_live_with_renewal(tmp_path: Path, monkeypatch, capsys) -> None:
    """Follow from two HTTP pages with a renewed credential and the exact callback."""
    call, run = caller(), uuid4()
    dispatcher, operations, verifier, storage = bind_reader(call)
    fields = {**watcher.SELECTION, "run_id": str(run), "start": "history"}
    first = page(0, "launch.waiting", "stage.ready")
    second = page(2, "stage.admitted", "stage.accepted")
    live = page(4, "stage.waiting", "request.opened", "stage.failed", "run.ended")
    storage.subscription_page.side_effect = [
        {**first, "more": True, "cut_cursor": second["cursor"]},
        second,
        live,
        page(8),
    ]
    profile = MissionctlProfile("http://fixture", "profile", "agent")
    log = watcher.RunLog(str(run), tmp_path / "events.jsonl")
    app = Starlette(routes=ApiBinder(dispatcher, operations).routes())
    transport = httpx.ASGITransport(app=app)
    monkeypatch.setattr(
        watcher.httpx, "AsyncClient", partial(httpx.AsyncClient, transport=transport)
    )
    await watcher.replay(profile, log)
    assert log.sequence == 4
    assert storage.subscription_page.await_args.args[6] == UUID(second["cursor"])
    assert storage.subscription_page.await_args.args[2] == call.record_reader
    view = storage.subscription_page.await_args.args[4]
    assert view["status_operation"] == RUN_SUBSCRIPTION.name and "budget_operation" not in view
    restored = watcher.RunLog(str(run), log.path)
    restored.restore()
    assert restored.request()["cursor"] == second["cursor"]
    binder = SocketIoBinder(dispatcher)
    binder.server = AsyncMock()
    await binder.connect("client", {}, {"token": "renewed"})
    binder.server.get_session.return_value = binder.server.save_session.await_args.args[1]
    assert (await binder.subscribe("client", {"run_id": str(run)}))["state"] == "unavailable"
    assert (await binder.subscribe("client", fields | {"detail": "activity"}))[
        "state"
    ] == "unavailable"
    client = watcher.socketio.AsyncClient()
    client.connect = AsyncMock()

    async def subscribe(event, request, **options):
        assert event == "subscribe"
        return await binder.subscribe("client", request)

    async def deliver(event, frame, **options):
        ack = await client.handlers["/"][event](frame)
        assert ack == {k: frame[k] for k in ("subscription", "generation", "delivery", "cursor")}
        return ack

    client.call = subscribe
    binder.server.call.side_effect = deliver
    monkeypatch.setattr(watcher.socketio, "AsyncClient", lambda **kwargs: client)
    await asyncio.wait_for(watcher.follow(replace(profile, token="renewed"), restored), 2)
    await binder.disconnect("client")
    assert restored.sequence == 8 and restored.ended and not binder.readers
    assert verifier.verify.await_args.args[0].token == "renewed"
    assert storage.subscription_page.await_args.args[5:7] == (UUID(live["cursor"]),) * 2
    notices = capsys.readouterr().out
    assert "stage.waiting ATTENTION" in notices and "run.ended" in notices
    assert len(log.path.read_text().splitlines()) == 3 and "renewed" not in log.path.read_text()
    assert "profile" not in log.path.read_text()


def test_bad_page_cannot_advance_log(tmp_path: Path) -> None:
    log = watcher.RunLog(str(uuid4()), tmp_path / "events.jsonl")
    bad = {**page(0, "stage.waiting"), **watcher.SELECTION, "run_id": log.run_id}
    bad["items"][0]["payload"]["body"] = "hidden"
    with pytest.raises(watcher.WatchError, match="unexpected field"):
        log.accept(bad, "live")
    for invalid in ({"state": "gap"}, {"state": "unsupported"}, bad | {"from": 4}):
        with pytest.raises(watcher.WatchError):
            log.accept(invalid, "live")
    assert not log.cursor and not log.path.exists()
