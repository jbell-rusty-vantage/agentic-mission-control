"""A positive status reply is evidence only for the key and payload actually dispatched."""

import httpx
import pytest

from mission_control.adapters.local.idempotent_effects import _observation


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({}, "confirmed"),
        ({"key": "other"}, "unconfirmed_observation"),
        ({"input_hash": "other"}, "unconfirmed_observation"),
        ({"state": "unknown"}, "unconfirmed_observation"),
        ({"operation_id": None}, "missing_operation_or_destination"),
        ({"destination": "   "}, "missing_operation_or_destination"),
    ],
)
@pytest.mark.asyncio
async def test_receipt_probe_requires_matching_evidence(changes, reason):
    body = {
        "state": "confirmed",
        "key": "original",
        "input_hash": "digest",
        "operation_id": "operation",
        "destination": "bucket/object",
        **changes,
    }
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json=body))
    async with httpx.AsyncClient(transport=transport) as client:
        observation, actual_reason = await _observation(
            client, "GET", "http://target/publish", {"Idempotency-Key": "original"}, "digest", True
        )
    assert actual_reason == reason
    assert observation == (body if reason == "confirmed" else None)
