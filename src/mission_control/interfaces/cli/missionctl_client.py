"""How `missionctl` sends one operation to the API (01, 7.4, the binders; A3; A6).

As the API binder takes it: one JSON object as the body, or `multipart/form-data` for an
operation with a document field; every try through `repeat_passing` (A6) with the one request id.
A server that does not answer is `SERVICE_UNAVAILABLE`, reason `mission_control`. The binder's
transport: the one act of sending, which `missionctl.py` calls; the profile it sends with is
`adapters/local/missionctl_profile.py`'s, and a refusal read back is the Surface generator's
`refusal_from_json`.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass

import httpx

from mission_control.adapters.local.missionctl_profile import MissionctlProfile
from mission_control.application.edge.edge_codes import edge_refusal
from mission_control.application.edge.repeat_passing import repeat_passing
from mission_control.domain.surface.edge_types import DispatchResult, JsonValue, RegistrySnapshot
from mission_control.domain.surface.surface_generator import refusal_from_json, routes
from mission_control.release import RELEASE

# A try's time limit: the server answers `show_status` within its probes' 2 seconds.
TRY_SECONDS = 30.0


@dataclass(frozen=True)
class Call:
    """One request to the API: the route, the fields, and the document and its field."""

    url: str
    name: str
    fields: Mapping[str, JsonValue]
    document_field: str | None
    document: bytes | None


async def send(
    client: httpx.AsyncClient, call: Call, token: str, request_id: str
) -> DispatchResult:
    """One try, as the API binder takes it: one JSON object as the body, or, for an operation with
    a document field, `multipart/form-data` with a part `request` holding the JSON object and a
    part named for the field holding the document's exact bytes (A3). A server that does not
    answer, or answers with no envelope, is `SERVICE_UNAVAILABLE`, reason `mission_control`."""
    headers = {
        "Authorization": f"Bearer {token}",
        "MC-Request-Id": request_id,
        "MC-Client-Release": RELEASE,
    }
    unavailable = DispatchResult(
        request_id,
        None,
        (edge_refusal("SERVICE_UNAVAILABLE", call.name, reason="mission_control"),),
    )
    try:
        if call.document_field is None:
            response = await client.post(call.url, json=dict(call.fields), headers=headers)
        else:
            request_part = json.dumps(dict(call.fields)).encode("utf-8")
            parts: dict[str, tuple[str | None, bytes, str]] = {
                "request": (None, request_part, "application/json"),
                call.document_field: (
                    call.document_field,
                    call.document or b"",
                    "application/octet-stream",
                ),
            }
            response = await client.post(call.url, files=parts, headers=headers)
        body = response.json()
    except (httpx.HTTPError, ValueError):  # no answer at that address, or no JSON
        return unavailable
    if not isinstance(body, dict) or "request_id" not in body:  # no envelope: no answer
        return unavailable
    answered_id = str(body["request_id"])
    try:
        refusals = tuple(refusal_from_json(item) for item in body.get("refusals") or ())
    except (KeyError, TypeError, AttributeError, ValueError):
        # An envelope whose refusal is malformed: a defect, not a server out of reach; it is
        # not repeated (R-01-62).
        return DispatchResult(answered_id, None, (edge_refusal("INTERNAL_ERROR", call.name),))
    return DispatchResult(answered_id, body.get("reply"), refusals)


async def call_server(
    snapshot: RegistrySnapshot,
    name: str,
    profile: MissionctlProfile,
    server: str,
    fields: Mapping[str, JsonValue],
    document: bytes | None,
    request_id: str,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    wait: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> DispatchResult:
    """The request to the API, through `repeat_passing` (A6): every try with the one request id.
    `transport` and `wait` are httpx's and asyncio's unless given."""
    route = next(route for route in routes(snapshot) if route.name == name)
    call = Call(server.rstrip("/") + route.path, name, fields, route.document_field, document)
    async with httpx.AsyncClient(timeout=TRY_SECONDS, transport=transport) as client:

        async def once(given: str) -> DispatchResult:
            return await send(client, call, profile.token, given)

        return await repeat_passing(once, request_id, wait=wait)
