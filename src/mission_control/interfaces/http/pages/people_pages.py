"""WebAuthn pages and exact, replayable person-action dispatch."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
from collections.abc import Mapping
from dataclasses import replace
from importlib.resources import files
from typing import Any, Protocol
from uuid import UUID, uuid4

from joserfc.errors import JoseError
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.routing import Route
from webauthn.authentication.verify_authentication_response import VerifiedAuthentication
from webauthn.helpers.exceptions import WebAuthnException
from webauthn.registration.verify_registration_response import VerifiedRegistration

from mission_control.application.access.access_surface import ACCESS_ACT_SHOW, ACCESS_REQUEST
from mission_control.application.control.control_surface import CONTROL_TAKEOVER_RETURN
from mission_control.application.people.page_acts import PersonReply
from mission_control.application.people.takeover import TransferRows
from mission_control.domain.surface.edge_types import CallContext, JsonValue, Presented, Refusal
from mission_control.domain.surface.materialize import published_name
from mission_control.domain.surface.surface_generator import envelope
from mission_control.interfaces.http.api_binder import Dispatch


def encoded(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def decoded(data: str) -> bytes:
    return base64.b64decode(data + "=" * (-len(data) % 4), altchars=b"-_", validate=True)


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def denied() -> JSONResponse:
    return JSONResponse(
        {"state": "unavailable"}, status_code=403, headers={"Cache-Control": "no-store"}
    )


class PeopleRows(TransferRows, Protocol):
    async def act(
        self,
        call: CallContext,
        mode: str,
        act_id: UUID | None,
        name: str,
        fields: Mapping[str, JsonValue],
    ) -> dict[str, Any]: ...
    async def enrol(
        self, row: dict[str, Any], token: str, credential: str, key: str, counter: int
    ) -> UUID | None: ...
    async def find(self, method: str, value: str) -> dict[str, Any] | None: ...
    async def confirm(
        self,
        row: dict[str, Any],
        state: str,
        purpose: str,
        counter: int,
        accepted: bool,
        act: UUID | None,
    ) -> bool: ...


class PageSigner(Protocol):
    def sign(self, typ: str, claims: dict[str, Any], life: int) -> str: ...
    def state(self, purpose: str, target: str) -> str: ...
    def challenge(self, state: str) -> bytes: ...
    def read(self, token: str, typ: str) -> dict[str, Any]: ...


class BrowserKeys(Protocol):
    origin: str

    def enrol_options(self, person: UUID, name: str, challenge: bytes) -> dict[str, Any]: ...
    def assertion_options(self, challenge: bytes) -> dict[str, Any]: ...
    def register(self, credential: dict[str, Any], challenge: bytes) -> VerifiedRegistration: ...
    def verify(
        self, credential: dict[str, Any], challenge: bytes, public_key: bytes, counter: int
    ) -> VerifiedAuthentication: ...


async def page_json(request: Request, maximum: int = 100000) -> dict[str, Any]:
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > maximum:
            raise ValueError("page request exceeds its bound")
        raw.extend(chunk)
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("page request must be an object")
    return data


class PeoplePages:
    def __init__(
        self, dispatcher: Dispatch, rows: PeopleRows, signer: PageSigner, passkeys: BrowserKeys
    ) -> None:
        self.dispatcher, self.rows, self.signer, self.passkeys = dispatcher, rows, signer, passkeys

    def routes(self) -> list[Route]:
        return [
            Route("/sign-in", self.page),
            Route("/enrol/{token}", self.page),
            Route("/acts/{act:uuid}", self.page),
            Route("/pages/people.js", self.script),
            Route("/sign-in/{step}", self.ceremony, methods=["POST"]),
            Route("/enrol/{token}/{step}", self.ceremony, methods=["POST"]),
            Route("/acts/{act:uuid}/{step}", self.ceremony, methods=["POST"]),
            Route("/acts", self.request_act, methods=["POST"]),
        ]

    async def script(self, request: Request) -> Response:
        source = files(__package__).joinpath("people.js").read_text(encoding="utf8")
        return Response(
            source,
            media_type="application/javascript",
            headers={"X-Content-Type-Options": "nosniff"},
        )

    async def page(self, request: Request) -> Response:
        act = request.path_params.get("act")
        title = (
            "Confirm action"
            if act
            else "Enroll a passkey"
            if "token" in request.path_params
            else "Sign in"
        )
        return HTMLResponse(
            f'<!doctype html><html lang="en"><meta charset="utf-8"><title>{title}</title>'
            f'<main><h1>{title}</h1><pre id="details"></pre>'
            f'<button id="confirm" disabled>{title}</button>'
            '<p role="status"></p></main><script src="/pages/people.js" defer></script></html>',
            headers={
                "Cache-Control": "no-store",
                "Referrer-Policy": "no-referrer",
                "Content-Security-Policy": (
                    "default-src 'none'; script-src 'self'; connect-src 'self'; "
                    "frame-ancestors 'none'; base-uri 'none'"
                ),
            },
        )

    def session(self, request: Request, request_id: str | None = None) -> Presented:
        token = request.cookies.get("mc_person", "")
        page = request.cookies.get("mc_page", "")
        if not page or not hmac.compare_digest(page, request.headers.get("X-MC-Page", "")):
            raise ValueError("page token")
        return Presented(token, "page", None, request_id or uuid4().hex, page_binding=digest(page))

    def origin_matches(self, request: Request) -> bool:
        return request.headers.get("origin") == self.passkeys.origin

    async def request_act(self, request: Request) -> Response:
        try:
            if not self.origin_matches(request):
                return denied()
            given = self.session(request, request.headers.get("mc-request-id"))
            fields = await page_json(request)
            result = await self.dispatcher.dispatch(
                published_name(ACCESS_REQUEST), "act", given, fields, None
            )
            return JSONResponse(envelope(result), status_code=403 if result.refusals else 200)
        except (JoseError, ValueError, KeyError, TypeError):
            return denied()

    def signed_in(self, subject: str) -> JSONResponse:
        page = secrets.token_urlsafe(32)
        token = self.signer.sign("person", {"sub": subject, "pth": digest(page)}, 43200)
        result = JSONResponse({"state": "signed_in"}, headers={"Cache-Control": "no-store"})
        secure = self.passkeys.origin.startswith("https://")
        for name, value, hidden in (("mc_person", token, True), ("mc_page", page, False)):
            result.set_cookie(
                name,
                value,
                max_age=43200,
                secure=secure,
                httponly=hidden,
                samesite="strict",
                path="/",
            )
        return result

    async def ceremony(self, request: Request) -> Response:
        if not self.origin_matches(request):
            return denied()
        try:
            return await self.handle(request, await page_json(request))
        except (JoseError, WebAuthnException, ValueError, KeyError, TypeError, UnicodeError):
            return denied()

    async def handle(self, request: Request, data: dict[str, Any]) -> Response:
        token = request.path_params.get("token")
        act = request.path_params.get("act")
        step = request.path_params["step"]
        purpose = "confirm" if act else "enrol" if token else "sign_in"
        target = f"act:{act}" if act else digest(token) if token else ""
        owner = call = pending = None
        if purpose == "enrol":
            owner = await self.rows.find("enrol", target)
            if not owner:
                return denied()
        if act:
            presented = self.session(request, str(act))
            show = published_name(ACCESS_ACT_SHOW)
            _, call = await self.dispatcher.authenticate(presented, show)
            if isinstance(call, Refusal) or not call.authority_reader.allows(show):
                return denied()
            call = call.for_operation(show)
            pending = await self.rows.act(call, "show", act, "", {})
            if pending["state"] not in {"pending", "settled"}:
                return denied()
            if step == "show":
                return JSONResponse(pending, headers={"Cache-Control": "no-store"})
            if pending["state"] == "settled":
                return JSONResponse(pending["reply"])
        if step == "options":
            state = self.signer.state(purpose, target)
            challenge = self.signer.challenge(state)
            options = (
                self.passkeys.enrol_options(UUID(owner["id"]), owner["name"], challenge)
                if owner
                else self.passkeys.assertion_options(challenge)
            )
            return JSONResponse(
                {"state": state, "options": options}, headers={"Cache-Control": "no-store"}
            )
        if step not in ({"confirm"} if act else {"verify"}):
            return denied()
        state = data["state"]
        claims = self.signer.read(state, "state")
        if (claims["purpose"], claims["for"]) != (purpose, target):
            return denied()
        credential = data["credential"]
        challenge = self.signer.challenge(state)
        if owner:
            registration = self.passkeys.register(credential, challenge)
            key = await self.rows.enrol(
                owner,
                target,
                encoded(registration.credential_id),
                encoded(registration.credential_public_key),
                registration.sign_count,
            )
            return self.signed_in(owner["name"]) if key else denied()
        person = await self.rows.find("credential", credential["id"])
        if not person or isinstance(call, Refusal) or (call and str(call.subject) != person["id"]):
            return denied()
        handle = credential.get("response", {}).get("userHandle")
        if handle and decoded(handle) != UUID(person["id"]).bytes:
            return denied()
        try:
            verified = self.passkeys.verify(
                credential, challenge, decoded(person["public_key"]), person["counter"]
            )
        except WebAuthnException:
            await self.rows.confirm(person, challenge.hex(), purpose, person["counter"], False, act)
            return denied()
        if not await self.rows.confirm(
            person, challenge.hex(), purpose, verified.new_sign_count, True, act
        ):
            return denied()
        if not act:
            return self.signed_in(person["name"])
        if pending is None or not isinstance(call, CallContext):
            return denied()
        result = await self.dispatcher.dispatch(
            pending["operation"],
            "act",
            replace(presented, asserted=UUID(person["passkey"])),
            pending["fields"],
            None,
        )
        reply = envelope(result)
        waiting_for_resume = (
            pending["operation"] == published_name(CONTROL_TAKEOVER_RETURN)
            and isinstance(result.reply, PersonReply)
            and result.reply.receipt.get("state") == "other_pause"
        )
        if not waiting_for_resume and not any(r.retry_safe for r in result.refusals):
            await self.rows.act(call, "finish", act, "", reply)
        return JSONResponse(reply, status_code=403 if result.refusals else 200)
