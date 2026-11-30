"""The Operation dispatcher (01, 7.6): the one function every binder calls.

It carries a call from a transport to a handler and back, and makes every refusal the edge itself
can give. It hides the request id, the order of the checks (A5), the comparison of a client's
release with an operation's contract, the parsing of a request, the turning of a fault into a
refusal, and the repeat after a passing fault (A6). It writes nothing (invariant 2), and no
handler runs before the verifier has returned a call context and the checks of A5's steps 3 to 6
have passed (invariant 1).
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import replace
from typing import Any, Protocol

from mission_control.application.edge.edge_codes import (
    EDGE_CODES,
    REASON_WHY,
    REQUEST_ID_WHY,
    edge_refusal,
    request_invalid,
)
from mission_control.application.edge.repeat_passing import repeat_passing
from mission_control.application.edge.request_parse import (
    ParseError,
    is_request_id,
    mint_request_id,
    parse,
)
from mission_control.application.edge.request_verifier import RequestVerifier
from mission_control.application.ports.faults import ServiceUnavailable, StoreUnavailable
from mission_control.domain.surface.edge_types import (
    CallContext,
    DispatchResult,
    JsonValue,
    OperationEntry,
    OperationMode,
    Presented,
    Refusal,
    RegistrySnapshot,
)
from mission_control.domain.surface.operation_registry import OperationRegistry, changed_since

_LOG = logging.getLogger("mission_control.edge")
_WHY_LONGEST = 500
_RELEASE = re.compile(r"(\d+)\.(\d+)\.(\d+)")


class Guard(Protocol):
    """A check another specification registers; it can only refuse (R-01-57)."""

    async def allows(
        self, call: CallContext, entry: OperationEntry, request: Any
    ) -> Refusal | None: ...


def _release_order(release: str) -> tuple[int, tuple[int, ...]]:
    """Releases ordered as triples of integers (A2). A release that is not a triple, such as the
    working tree's `dev`, sorts after every cut one."""
    match = _RELEASE.fullmatch(release)
    if match is None:
        return (1, ())
    return (0, tuple(int(part) for part in match.groups()))


def _cut_why(changes: tuple[str, ...]) -> str:
    """A5, step 4: what changed, joined by `; `, cut at 500 characters with "and <n> more" in
    place of the rest."""
    whole = "; ".join(changes)
    if len(whole) <= _WHY_LONGEST:
        return whole
    for kept in range(len(changes) - 1, 0, -1):
        text = "; ".join(changes[:kept]) + f"; and {len(changes) - kept} more"
        if len(text) <= _WHY_LONGEST:
            return text
    return f"and {len(changes)} more"


def _as_refusals(out: object) -> tuple[Refusal, ...] | None:
    """A handler's result as refusals, or None when it is a reply."""
    if isinstance(out, Refusal):
        return (out,)
    if isinstance(out, tuple) and out and all(isinstance(item, Refusal) for item in out):
        return out
    return None


class OperationDispatcher:
    def __init__(
        self,
        registry: OperationRegistry,
        verifier: RequestVerifier,
        current: RegistrySnapshot,
        earlier: Mapping[str, RegistrySnapshot],
        guards: tuple[Guard, ...],
        *,
        wait: Callable[[float], Awaitable[None]] | None = None,
    ) -> None:
        self._registry = registry
        self._wait = wait
        self._verifier = verifier
        self._current = current
        self._earlier = earlier
        self._guards = guards

    def _name_the_call(self, presented: Presented, what: str) -> tuple[str, Refusal | None]:
        """A5, step 0: the given request id, or a new UUID version 7; a given id of another form
        is replaced by a new one, and the call refused."""
        given = presented.request_id
        if given is None:
            return mint_request_id(), None
        if is_request_id(given):
            return given, None
        refusal = edge_refusal("REQUEST_INVALID", what, reason="wrong_type", why=REQUEST_ID_WHY)
        return mint_request_id(), refusal

    def _fault(self, request_id: str, what: str, error: Exception) -> Refusal:
        """A5, step 0, the mapping of faults; any fault but the two is logged with the request id
        and carries nothing of its own text to the caller (R-01-62)."""
        if isinstance(error, StoreUnavailable):
            return edge_refusal("STORE_UNAVAILABLE", what, reason=error.reason)
        if isinstance(error, ServiceUnavailable):
            return edge_refusal("SERVICE_UNAVAILABLE", what, reason=error.reason)
        line = {"event": "fault", "request_id": request_id, "fault": type(error).__name__}
        _LOG.error(json.dumps(line, sort_keys=True), exc_info=error)
        return edge_refusal("INTERNAL_ERROR", what)

    def _defect(self, request_id: str, name: str, codes: list[str]) -> Refusal:
        line = {"event": "defect", "request_id": request_id, "operation": name, "codes": codes}
        _LOG.error(json.dumps(line, sort_keys=True))
        return edge_refusal("INTERNAL_ERROR", name)

    async def dispatch(
        self,
        name: str,
        mode: OperationMode,
        presented: Presented,
        fields: Mapping[str, JsonValue],
        document: bytes | None,
    ) -> DispatchResult:
        """A5, `dispatch`: the checks in their order; the first refusal is the result."""
        request_id, refused = self._name_the_call(presented, name)
        if refused is not None:
            return DispatchResult(request_id=request_id, reply=None, refusals=(refused,))
        try:
            return await self._dispatch(request_id, name, mode, presented, fields, document)
        except Exception as error:
            refusal = self._fault(request_id, name, error)
            return DispatchResult(request_id=request_id, reply=None, refusals=(refusal,))

    async def _dispatch(
        self,
        request_id: str,
        name: str,
        mode: OperationMode,
        presented: Presented,
        fields: Mapping[str, JsonValue],
        document: bytes | None,
    ) -> DispatchResult:
        def refused(*refusals: Refusal) -> DispatchResult:
            return DispatchResult(request_id=request_id, reply=None, refusals=refusals)

        call = await self._verifier.verify(presented, request_id, name)
        if isinstance(call, Refusal):
            return refused(call)
        entry = self._registry.get(name)
        if entry is None:
            return refused(edge_refusal("OPERATION_UNKNOWN", name, reason="no_such_name"))
        if entry.mode != mode:
            return refused(edge_refusal("OPERATION_UNKNOWN", name, reason="wrong_mode"))
        if presented.transport not in entry.surfaces:
            return refused(edge_refusal("OPERATION_UNKNOWN", name, reason="not_on_transport"))
        kind = call.actor_chain[-1].kind
        if entry.person_only and kind != "person":
            return refused(edge_refusal("PERSON_ONLY", name))
        if kind not in entry.principals or (kind == "service" and presented.transport != "api"):
            why = EDGE_CODES["KIND_NOT_ALLOWED"].why.format(kind=kind)
            return refused(edge_refusal("KIND_NOT_ALLOWED", name, why=why))
        changed = self._compare_release(entry, call)
        if changed is not None:
            return refused(changed)
        try:
            request = parse(entry.request, fields, document, entry.document_field)
        except ParseError as error:
            words = {"field": error.field or "", "expected": error.expected}
            return refused(request_invalid(name, error.reason, **words))
        for guard in self._guards:
            refusal = await guard.allows(call, entry, request)
            if refusal is not None:
                return refused(refusal)
        out = await entry.handler(call, request)
        refusals = _as_refusals(out)
        if refusals is not None:
            wrong = [
                r.code
                for r in refusals
                if r.code in EDGE_CODES or r.code not in self._current.codes
            ]
            if wrong:
                return refused(self._defect(request_id, name, wrong))
            return refused(*refusals)
        if not isinstance(out, entry.reply):
            return refused(self._defect(request_id, name, [type(out).__name__]))
        return DispatchResult(request_id=request_id, reply=out, refusals=())

    def _compare_release(self, entry: OperationEntry, call: CallContext) -> Refusal | None:
        """A5, step 4: an act from a client of another release. A read is never compared
        (R-01-43)."""
        stated, current = call.client_release, self._current
        if entry.mode != "act" or stated is None or stated == current.release:
            return None
        old = self._earlier.get(stated)
        name = entry.name
        if old is None:
            if _release_order(stated) > _release_order(current.release):
                why = REASON_WHY["client_newer"].format(release=stated, current=current.release)
                reason = "client_newer"
            else:
                why = REASON_WHY["client_too_old"].format(release=stated)
                reason = "client_too_old"
            return edge_refusal("CLIENT_CONTRACT_CHANGED", name, reason=reason, why=why)
        before, now = old.entries.get(name), current.entries.get(name)
        if before is not None and now is not None and before.contract_hash != now.contract_hash:
            why = _cut_why(changed_since(before, now))
            return edge_refusal("CLIENT_CONTRACT_CHANGED", name, reason="changed", why=why)
        return None

    async def dispatch_for_agent(
        self,
        name: str,
        mode: OperationMode,
        presented: Presented,
        fields: Mapping[str, JsonValue],
        document: bytes | None,
    ) -> DispatchResult:
        """A6: `repeat_passing` over `dispatch`, the request id minted once, before the first
        try, so that every try carries it."""
        request_id = presented.request_id or mint_request_id()

        async def once(given: str) -> DispatchResult:
            return await self.dispatch(
                name, mode, replace(presented, request_id=given), fields, document
            )

        if self._wait is None:
            return await repeat_passing(once, request_id)
        return await repeat_passing(once, request_id, wait=self._wait)

    async def authenticate(
        self, presented: Presented, what: str
    ) -> tuple[str, CallContext | Refusal]:
        """A5, `authenticate`: for a request that names no operation (`what` is "tools/list" or
        "connect"), the request id and the call context, or the refusal."""
        request_id, refused = self._name_the_call(presented, what)
        if refused is not None:
            return request_id, refused
        try:
            return request_id, await self._verifier.verify(presented, request_id, what)
        except Exception as error:
            return request_id, self._fault(request_id, what, error)
