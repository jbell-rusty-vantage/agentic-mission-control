"""A stale covered attempt or incomplete terminal record never publishes a replacement head."""

from unittest.mock import AsyncMock, Mock

import pytest

from mission_control.adapters.temporal.runtime.activities.call_activity import CallActivities


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"caller_current": False}, "stopped"),
        ({"caller_current": False, "caller_settlement": "incomplete"}, "incomplete"),
        ({"exports": {}}, "fault"),
        ({"terminal_cause": "inconsistent"}, "uncertain"),
        ({"terminal_cause": "cancelled"}, "stopped"),
        ({"terminal_cause": "failed"}, "fault"),
        ({"terminal_cause": "rejected"}, "incomplete"),
    ],
)
async def test_terminal_without_delivery(changes, expected):
    recorder = Mock()
    activities = CallActivities(Mock(), Mock(), Mock(), recorder)
    activities._status = AsyncMock(
        return_value={
            "status": "ended",
            "terminal_cause": "accepted",
            "caller_current": True,
            "caller_settlement": None,
            "required_exports": ["answer"],
            "exports": {"answer": {"hash": "original"}},
            **changes,
        }
    )
    assert await activities.reconcile(Mock()) == expected
    recorder.custody.get.assert_not_called()
    recorder.sink.assert_not_called()
