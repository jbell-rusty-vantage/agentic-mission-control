"""The Socket.IO binder, served by the API process (01, 7.4, the binders; R-01-2, R-01-51).

It calls the Operation dispatcher's `authenticate` when a connection opens, and no more: the one
verifier stands in front of this surface too. A connection whose credential the verifier refuses
is refused at connect: the client is given the refusal's code as the message and the envelope
as the data of its `connect_error`. A subscription is opened by an operation like any other; what
flows on a connection afterwards, and the re-check of the credential while it is open, are 18's.

The credential is the `token` of the connection's `auth` object, or the `Authorization: Bearer`
header of its first request. `request_id` in `auth` is the request id, as on the other surfaces:
a string passes as given, anything else as `""`, and the dispatcher refuses one of another form
(A5, step 0), so a stated id is never replaced in silence.
The namespace is the default one, `/`, at the path `/socket.io` of the API process.
"""

from __future__ import annotations

from typing import Any

import socketio
from socketio.exceptions import ConnectionRefusedError as SocketConnectionRefused
from starlette.types import ASGIApp

from mission_control.domain.surface.edge_types import DispatchResult, Presented, Refusal
from mission_control.domain.surface.surface_generator import envelope
from mission_control.interfaces.http.api_binder import Dispatcher, bearer_of

NAMESPACE = "/"
PATH = "socket.io"
WHAT = "connect"


class SocketIoBinder:
    def __init__(self, dispatcher: Dispatcher) -> None:
        self.dispatcher = dispatcher
        self.server = socketio.AsyncServer(async_mode="asgi")
        self.server.on("connect", self.connect, namespace=NAMESPACE)

    async def connect(self, sid: str, environ: dict[str, Any], auth: Any = None) -> None:
        given = auth if isinstance(auth, dict) else {}
        token = given.get("token")
        request_id = given.get("request_id")
        presented = Presented(
            token=token
            if isinstance(token, str) and token
            else bearer_of(environ.get("HTTP_AUTHORIZATION")),
            transport="socketio",
            client_release=None,
            request_id=None
            if request_id is None
            else request_id
            if isinstance(request_id, str)
            else "",
        )
        request_id_used, call = await self.dispatcher.authenticate(presented, WHAT)
        if isinstance(call, Refusal):
            refused = envelope(DispatchResult(request_id_used, None, (call,)))
            raise SocketConnectionRefused(call.code, refused)  # the message, then the envelope
        await self.server.save_session(sid, {"request_id": request_id_used}, namespace=NAMESPACE)

    def wrap(self, app: ASGIApp) -> socketio.ASGIApp:
        """The API's app, with the namespace served beside it at `/socket.io`."""
        return socketio.ASGIApp(self.server, other_asgi_app=app, socketio_path=PATH)
