from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from tests.tables.scheduler.test_loop_controller import unit

from mission_control.domain.engine.scheduler.stagger import stagger_gate


@pytest.mark.parametrize(
    ("pilot_status", "first_call", "now", "trigger"),
    [
        ("running", 4.999, 5, "first_model_call"),
        ("running", 5, 5, "first_model_call"),
        ("running", 5.001, 6, "timeout"),
        ("running", None, 4.999, None),
        ("skipped", None, 5, "timeout"),
    ],
)
def test_stagger_boundary(pilot_status, first_call, now, trigger):
    origin = datetime(2026, 1, 1, tzinfo=UTC)

    def at(offset):
        return origin + timedelta(seconds=offset)

    first = replace(
        unit("fan/item:a/work", "fan/work", pilot_status),
        parent="fan",
        admitted_at=None if pilot_status == "skipped" else origin,
        first_model_call_at=at(first_call) if first_call is not None else None,
    )
    peer = replace(unit("fan/item:b/work", "fan/work", "ready"), parent="fan")
    host = replace(
        unit("fan", "fan", "ready"),
        kind="map",
        expansion={
            "stagger": {"prefix_bytes": 129},
            "opened_at": origin.isoformat(),
            "members": [
                {"prefix": "fan/item:a", "units": [first.address]},
                {"prefix": "fan/item:b", "units": [peer.address]},
            ],
        },
    )
    units = {u.address: u for u in (first, peer, host)}
    assert stagger_gate(first, units, at(now)) is None
    retry, witness = stagger_gate(peer, units, at(now))
    assert witness.get("trigger") == trigger
    assert retry == (at(5) if trigger is None else None)
