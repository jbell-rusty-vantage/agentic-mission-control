"""Check delivery credit, opaque audience selection and generated subscription parity."""

import asyncio
from dataclasses import replace
from typing import Any
from uuid import uuid4

from tools.record.subscription_contract import FUNCTION, ROOT, allowlist, reference

from mission_control.application.record.record_stream import (
    SubscriptionRequest,
    describe_page,
    read_prefix,
    selection,
)
from mission_control.domain.record import run_events as events
from mission_control.domain.surface.edge_types import (
    Actor,
    CallContext,
    Presented,
    PrincipalId,
    TenantId,
)
from mission_control.interfaces.socketio.run_subscription import DeliveryWindow, RunSubscription


def test_declared_facts_and_generated_readers_match() -> None:
    source = FUNCTION.read_text(encoding="utf-8")
    assert allowlist(source) == source
    assert (ROOT / "docs/run-subscription.md").read_text(encoding="utf-8") == reference()
    assert len(events.FACTS) == len(events.KINDS)
    assert events.KINDS.isdisjoint(events.CONTROLS)
    old = (FUNCTION.parent / "read_run_feed.sql").read_text(encoding="utf-8")
    for fact in events.FACTS:
        assert (f"'{fact.kind}'" in old) == fact.legacy
        assert fact.source in events.PAYLOADS
        required = {k for k in events.PAYLOADS[fact.source] if not k.endswith("?")}
        assert required == events.EXAMPLES[fact.source].keys() - {"filled_in"}


def test_structural_segments_and_normalized_selection() -> None:
    assert read_prefix(()) == ""
    assert read_prefix(("map", "item:one/two")) == "map/item:one%2Ftwo"
    assert read_prefix(("map", "item:%2F")) == "map/item:%252F"
    for bad in ("", "x/y", "entry:1", "item:", "item:\x00", "sub:bad%zz"):
        assert read_prefix(("map", bad)) is None
    person = PrincipalId(uuid4())
    call = CallContext(
        TenantId(uuid4()), "test", person, (Actor(person, "person"),), {}, "a", "api", None
    )
    ask = SubscriptionRequest(uuid4(), events.PROTOCOL, kinds=("run.started", "run.ended"))
    view = selection(call, ask)
    assert view and view["subject"] == str(person)
    assert selection(call, replace(ask, limit=1, kinds=tuple(reversed(ask.kinds)))) == view
    assert selection(call, replace(ask, depth=0)) != view
    assert selection(call, replace(ask, detail="status")) != view
    assert selection(call, replace(ask, cursor=uuid4())) is None
    assert selection(call, replace(ask, kinds=("run.ended", "run.ended"))) is None
    assert selection(call, replace(ask, kinds=("entry.closed",), detail="status")) is None
    assert selection(call, replace(ask, kinds=("entry.opened",))) is None
    assert selection(call, replace(ask, kinds=("entry.opened", "entry.closed"))) is not None
    assert selection(call, replace(ask, heads=("missing",))) is None
    assert selection(call, replace(ask, protocol="mc.subscription/2")) is None
    assert selection(call, replace(ask, start="resume")) is None
    assert (
        describe_page({"state": "changes", "items": [{"kind": "unknown"}]}, ask)["state"] == "gap"
    )


def test_credit_belongs_to_one_exact_callback() -> None:
    window = DeliveryWindow("subject", "epoch")
    page = {"state": "changes", "cursor": "current", "items": []}
    assert window.bind(page, events.CONTROL_BYTES) is None
    assert window.delivery == window.outstanding == 0
    assert window.bind(page, events.MAX_BYTES) is not None
    size = window.outstanding
    assert size > 0 and window.bind(page, events.MAX_BYTES) is None
    ack = {"subscription": "subject", "generation": "epoch", "delivery": 1, "cursor": "current"}
    for invalid in (
        {"delivery": True},
        {"delivery": 1.0},
        {"delivery": 2},
        {"generation": "previous"},
        {"cursor": "stale"},
        {"subscription": "peer"},
        {"extra": True},
    ):
        assert not window.acknowledge(ack | invalid)
        assert window.outstanding == size
    assert window.acknowledge(ack) and window.outstanding == 0
    assert not window.acknowledge(ack)


def test_lost_authority_discards_a_prepared_page() -> None:
    signals = []

    class Peer:
        async def emit(self, event: str, message: dict[str, Any], to: str) -> None:
            signals.append((event, message, to))

    class Revoked(RunSubscription):
        async def read(self, fields: dict[str, Any]) -> dict[str, Any]:
            assert fields["through"] == fields["cursor"] == "held"
            return {"state": "unavailable"}

    peer: Any = Peer()
    dispatcher: Any = None
    credential = Presented(None, "socketio", None, None)
    reader = Revoked(peer, dispatcher, "socket", credential, DeliveryWindow("scope", "new"))
    page = {"state": "changes", "cursor": "held", "scope": "first", "items": [{"seq": 1}]}
    assert not asyncio.run(reader.send({}, page))
    assert len(signals) == 1
    kind, reply, target = signals[0]
    assert kind == "gap" and target == "socket" and reply["reason"] == "unavailable"
    assert reply.keys() == {"protocol", "subscription", "generation", "reason"}
