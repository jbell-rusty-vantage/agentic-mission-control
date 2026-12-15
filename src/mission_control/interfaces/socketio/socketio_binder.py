"""The Socket.IO binder, served by the API process (01, 7.4, the binders; R-01-2, R-01-51).

A person or scoped submitting agent can follow the same pages as the HTTP reader. Each
socket has one outstanding page. An acknowledgement binds its cursor and generation.
The next read rechecks the credential and current subtree grant.

The credential is the `token` of the connection's `auth` object, or the `Authorization: Bearer`
header of its first request. `request_id` in `auth` is the request id, as on the other surfaces:
a string passes as given, anything else as `""`, and the dispatcher refuses one of another form
(A5, step 0), so a stated id is never replaced in silence.
The namespace is the default one, `/`, at the path `/socket.io` of the API process.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
from dataclasses import replace
from http.cookies import SimpleCookie
from typing import Any
from uuid import uuid4

import socketio
from socketio.exceptions import ConnectionRefusedError as SocketConnectionRefused
from starlette.types import ASGIApp

from mission_control.application.run.run_surface import RUN_FEED, RUN_SUBSCRIPTION
from mission_control.domain.record.run_events import PROJECTION, PROTOCOL
from mission_control.domain.surface.edge_types import DispatchResult, Presented, Refusal
from mission_control.domain.surface.surface_generator import envelope
from mission_control.interfaces.http.api_binder import (
    Dispatch,
    bearer_of,
    stated_request_id,
)
from mission_control.interfaces.socketio.run_subscription import DeliveryWindow, RunSubscription

NAMESPACE = "/"
PATH = "socket.io"
WHAT = "connect"
_FEED = RUN_FEED.name  # the original, unversioned reader
MAX_LIVE = 256
MAX_PER_PRINCIPAL = 8


class SocketIoBinder:
    """Bind authenticated subscriptions to a single connection and generation."""

    def __init__(self, dispatcher: Dispatch, pages_origin: str | None = None) -> None:
        self.pages_origin = pages_origin
        self.dispatcher = dispatcher
        self.server = socketio.AsyncServer(async_mode="asgi")
        self.server.on("connect", self.connect, namespace=NAMESPACE)
        self.server.on("subscribe", self.subscribe, namespace=NAMESPACE)
        self.server.on("disconnect", self.disconnect, namespace=NAMESPACE)
        self.feeds: dict[str, asyncio.Task[None]] = {}
        self.readers: dict[str, str] = {}

    async def connect(self, sid: str, environ: dict[str, Any], auth: Any = None) -> None:
        """Save the verified credential for fresh dispatch on every read."""
        given = auth if isinstance(auth, dict) else {}
        token = given.get("token")
        request_id = given.get("request_id")
        presented = Presented(
            token=token
            if isinstance(token, str) and token
            else bearer_of(environ.get("HTTP_AUTHORIZATION")),
            transport="socketio",
            client_release=None,
            request_id=stated_request_id(request_id),
        )
        if (
            not presented.token
            and self.pages_origin
            and environ.get("HTTP_ORIGIN") == self.pages_origin
        ):
            cookies = SimpleCookie()
            cookies.load(environ.get("HTTP_COOKIE", ""))
            binding = cookies.get("mc_page")
            credential = cookies.get("mc_person")
            browser_token = given.get("page")
            if (
                credential
                and binding
                and isinstance(browser_token, str)
                and hmac.compare_digest(binding.value, browser_token)
            ):
                presented = replace(
                    presented,
                    token=credential.value,
                    page_binding=hashlib.sha256(binding.value.encode()).hexdigest(),
                )
        request_id_used, call = await self.dispatcher.authenticate(presented, WHAT)
        if isinstance(call, Refusal):
            refused = envelope(DispatchResult(request_id_used, None, (call,)))
            raise SocketConnectionRefused(call.code, refused)  # the message, then the envelope
        caller = call.actor_chain[-1]
        await self.server.save_session(
            sid,
            {
                "request_id": request_id_used,
                "credential": presented,
                "person": caller.kind == "person",
                "status_reader": caller.kind == "agent"
                and call.authority_reader.is_scoped
                and call.authority_reader.allows(RUN_SUBSCRIPTION.name),
                "principal": str(caller.principal),
            },
            namespace=NAMESPACE,
        )

    async def disconnect(self, sid: str, reason: str | None = None) -> None:
        """Stop the active generation and free its slot."""
        self.readers.pop(sid, None)
        task = self.feeds.pop(sid, None)
        if task and task is not asyncio.current_task():
            task.cancel()

    async def subscribe(self, sid: str, fields: Any) -> dict[str, str]:
        """Negotiate delivery. Only the read dispatcher can authorize a run."""
        session = await self.server.get_session(sid, namespace=NAMESPACE)
        if not isinstance(fields, dict):
            return {"state": "unavailable"}
        if not session["person"] and not (
            session["status_reader"] and "protocol" in fields and fields.get("detail") == "status"
        ):
            return {"state": "unavailable"}
        if "protocol" in fields and (
            fields["protocol"] != PROTOCOL or fields.get("projection", PROJECTION) != PROJECTION
        ):
            return {"state": "unsupported"}
        await self.disconnect(sid)
        generation = uuid4().hex
        if "protocol" in fields:
            principal = session["principal"]
            if (
                len(self.readers) >= MAX_LIVE
                or list(self.readers.values()).count(principal) >= MAX_PER_PRINCIPAL
            ):
                return {"state": "busy"}
            self.readers[sid] = principal
            window = DeliveryWindow(uuid4().hex, generation)
            stream = RunSubscription(
                self.server, self.dispatcher, sid, session["credential"], window
            )
            self.feeds[sid] = asyncio.create_task(self.follow(sid, stream, dict(fields)))
            return {
                "state": "subscribed",
                "protocol": PROTOCOL,
                "projection": PROJECTION,
                "generation": generation,
                "subscription": window.subscription,
            }
        self.feeds[sid] = asyncio.create_task(
            self.deliver(sid, session["credential"], dict(fields), generation)
        )
        return {"state": "subscribed", "generation": generation}

    async def follow(self, sid: str, stream: RunSubscription, fields: dict[str, Any]) -> None:
        """Release only this versioned subscription's slot on teardown.

        Args:
            sid: The connection holding the active generation.
            stream: The reader's bounded delivery window.
            fields: The negotiated target and selection.
        """
        try:
            await stream.deliver(fields)
        finally:
            if self.feeds.get(sid) is asyncio.current_task():
                self.feeds.pop(sid, None)
                self.readers.pop(sid, None)

    async def deliver(
        self, sid: str, credential: Presented, fields: dict[str, Any], generation: str
    ) -> None:
        """Serve the original person-only feed with its two-field callback."""
        try:
            while True:
                result = await self.dispatcher.dispatch(
                    _FEED,
                    "read",
                    replace(credential, request_id=uuid4().hex),
                    fields,
                    None,
                )
                page = getattr(result.reply, "receipt", {}) if not result.refusals else {}
                if page.get("state") not in {"snapshot", "changes"}:
                    # A refusal's code (U23), or the feed's own word to narrow or resync
                    # (`narrow_prefix`, `unknown_cursor`).
                    reason = result.refusals[0].code if result.refusals else page.get("state")
                    await self.server.emit(
                        "gap", {"generation": generation, "reason": reason}, to=sid
                    )
                    return
                if page["state"] == "snapshot" or page["items"]:
                    ack = await self.server.call(
                        page["state"], {"generation": generation, **page}, to=sid, timeout=30
                    )
                    if ack != {"generation": generation, "cursor": page["cursor"]}:
                        await self.server.emit("resync", {"generation": generation}, to=sid)
                        return
                fields["cursor"] = page["cursor"]
                if not page.get("more"):
                    await asyncio.sleep(0.25)
        except socketio.exceptions.TimeoutError:
            await self.server.emit("resync", {"generation": generation}, to=sid)
        finally:
            if self.feeds.get(sid) is asyncio.current_task():
                self.feeds.pop(sid, None)

    def wrap(self, app: ASGIApp) -> socketio.ASGIApp:
        """The API's app, with the namespace served beside it at `/socket.io`."""
        return socketio.ASGIApp(self.server, other_asgi_app=app, socketio_path=PATH)
