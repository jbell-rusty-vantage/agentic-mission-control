"""Deliver the negotiated run projection with one page of outstanding credit.

SocketIoBinder owns the connection and cancels the previous generation.
Every poll and every final grant check goes through the same read dispatcher.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, replace
from time import monotonic
from typing import Any
from uuid import uuid4

import socketio

from mission_control.application.run.run_surface import RUN_SUBSCRIPTION
from mission_control.domain.record.run_events import CONTROL_BYTES, MAX_BYTES, PROTOCOL
from mission_control.domain.surface.edge_types import Presented
from mission_control.interfaces.http.api_binder import Dispatch

ACK_SECONDS = 30
POLL_SECONDS = 0.25


@dataclass
class DeliveryWindow:
    """Track only the uncompressed application bytes awaiting this connection's callback."""

    subscription: str
    generation: str
    delivery: int = 0
    outstanding: int = 0
    sent_at: float = 0
    cursor: str = ""

    def bind(self, page: dict[str, Any], budget: int) -> dict[str, Any] | None:
        """Reserve credit for the exact serialized event and its data, leaving room for control.

        Args:
            page: The checked page supplied by the common projection.
            budget: Negotiated maximum, including outstanding data.
        """
        if self.outstanding:
            return None
        frame = {
            **page,
            "subscription": self.subscription,
            "generation": self.generation,
            "delivery": self.delivery + 1,
        }
        encoded = json.dumps([page["state"], frame], separators=(",", ":"), allow_nan=False)
        size = len(encoded.encode("utf-8"))
        if size > min(MAX_BYTES, budget) - CONTROL_BYTES:
            return None
        self.delivery += 1
        self.cursor = page["cursor"]
        self.outstanding = size
        self.sent_at = monotonic()
        return frame

    def acknowledge(self, value: object) -> bool:
        """Release credit only once and only for the exact issued page.

        Args:
            value: Result of the callback on the sending connection.
        """
        if not self.outstanding or not isinstance(value, dict):
            return False
        if type(value.get("delivery")) is not int or value != {
            "subscription": self.subscription,
            "generation": self.generation,
            "delivery": self.delivery,
            "cursor": self.cursor,
        }:
            return False
        self.outstanding = 0
        return True


class RunSubscription:
    """Serve one reader, socket and generation with no prefetch or background writer."""

    def __init__(
        self,
        server: socketio.AsyncServer,
        dispatcher: Dispatch,
        sid: str,
        credential: Presented,
        window: DeliveryWindow,
    ) -> None:
        self.server = server
        self.dispatcher = dispatcher
        self.sid = sid
        self.credential = credential
        self.window = window

    async def read(self, fields: dict[str, Any]) -> dict[str, Any]:
        """Reauthenticate the connection for this selection.

        Args:
            fields: The original selection with the last acknowledged boundary.
        """
        result = await self.dispatcher.dispatch(
            RUN_SUBSCRIPTION.name,
            "read",
            replace(self.credential, request_id=uuid4().hex),
            fields,
            None,
        )
        if result.refusals:
            return {"state": "unavailable"}
        return dict(getattr(result.reply, "receipt", {}))

    async def signal(self, kind: str, reason: str) -> None:
        """Send a control message with no target, private cursor or record counts.

        Args:
            kind: A gap, behind or resync indication.
            reason: A closed protocol reason.
        """
        await self.server.emit(
            kind,
            {
                "protocol": PROTOCOL,
                "subscription": self.window.subscription,
                "generation": self.window.generation,
                "reason": reason,
            },
            to=self.sid,
        )

    async def send(self, fields: dict[str, Any], page: dict[str, Any]) -> bool:
        """Recheck the prepared boundary before sending and wait for local commit.

        Args:
            fields: This subscription's selection.
            page: One immutable page, with credit reserved before dispatch.
        """
        frame = self.window.bind(page, fields.get("max_bytes", MAX_BYTES))
        if frame is None:
            await self.signal("behind", "byte_limit")
            await self.signal("resync", "byte_limit")
            return False
        check = await self.read(
            dict(fields, start="resume", cursor=page["cursor"], through=page["cursor"], limit=1)
        )
        if check.get("state") != "changes" or check.get("scope") != page["scope"]:
            await self.signal("gap", "unavailable")
            return False
        try:
            ack = await self.server.call(page["state"], frame, to=self.sid, timeout=ACK_SECONDS)
        except socketio.exceptions.TimeoutError:
            await self.signal("behind", "ack_timeout")
            await self.signal("resync", "ack_timeout")
            return False
        if not self.window.acknowledge(ack):
            await self.signal("resync", "invalid_ack")
            return False
        return True

    async def deliver(self, fields: dict[str, Any]) -> None:
        """Read a bounded suffix after the committed mark until replaced or disconnected.

        Args:
            fields: An independent copy of the subscribe request for this generation.
        """
        while True:
            page = await self.read(fields)
            state = page.get("state")
            if state not in {"snapshot", "changes"}:
                reason = (
                    state if state in {"unsupported", "gap", "narrow_prefix"} else "unavailable"
                )
                await self.signal("gap", reason)
                return
            if state == "snapshot" or page["items"]:
                if not await self.send(fields, page):
                    return
            fields.update(start="resume", cursor=page["cursor"])
            if not page["more"]:
                if fields.get("through"):
                    return
                await asyncio.sleep(POLL_SECONDS)
