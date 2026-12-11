"""The Operation dispatcher (01, 7.6): the one function every binder calls.

It carries a call from a transport to a handler and back, and makes every refusal the edge itself
can give. It hides the request id, the order of the checks (A5), the comparison of a client's
release with an operation's contract, the parsing of a request, the turning of a fault into a
refusal, and the repeat after a passing fault (A6). It writes nothing (invariant 2), and no
handler runs before the verifier has returned a call context and the checks of A5's steps 3 to 6
have passed (invariant 1).

`fault_refusal` and `check_handler_result` map faults and handler results, which
`dispatch_local` shares (A5: "mapped as step 7 of `dispatch`").
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Collection, Mapping
from dataclasses import replace
from typing import Any, Protocol

from mission_control.application.edge.edge_codes import EDGE_CODES, edge_refusal, log_event
from mission_control.application.edge.repeat_passing import repeat_passing
from mission_control.application.edge.request_parse import (
    ParseError,
    accept_request_id,
    mint_request_id,
    parse,
    parse_refusal,
)
from mission_control.application.edge.request_verifier import RequestVerifier
from mission_control.application.ports.faults import ServiceUnavailable, StoreUnavailable
from mission_control.domain.surface.compatibility import changed_since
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
from mission_control.domain.surface.operation_registry import OperationRegistry, version_triple

_WHY_LONGEST = 500


class Guard(Protocol):
    """A check another specification registers; it can only refuse (R-01-57)."""

    async def allows(
        self, call: CallContext, entry: OperationEntry, request: Any
    ) -> Refusal | None: ...


def _release_sort_key(release: str) -> tuple[int, tuple[int, ...]]:
    """Releases ordered as triples of integers (A2). A release that is not a triple, such as the
    working tree's `dev`, sorts after every cut one."""
    triple = version_triple(release)
    return (1, ()) if triple is None else (0, triple)


def _summarize_changes(changes: tuple[str, ...]) -> str:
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


def fault_refusal(request_id: str, what: str, error: Exception) -> Refusal:
    """A5, step 0, the mapping of faults: `StoreUnavailable` and `ServiceUnavailable` with their
    reason; any other fault logged with the request id and refused `INTERNAL_ERROR`, with nothing
    of its own text (R-01-62)."""
    if isinstance(error, StoreUnavailable):
        return edge_refusal("STORE_UNAVAILABLE", what, reason=error.reason)
    if isinstance(error, ServiceUnavailable):
        return edge_refusal("SERVICE_UNAVAILABLE", what, reason=error.reason)
    log_event(
        "fault",
        level=logging.ERROR,
        error=error,
        request_id=request_id,
        fault=type(error).__name__,
    )
    return edge_refusal("INTERNAL_ERROR", what)


def check_handler_result(
    request_id: str,
    name: str,
    out: object,
    codes: Collection[str],
    reply: type | None = None,
) -> DispatchResult:
    """A5, step 7: a handler's result. A refusal, or a tuple of one or more, is the result,
    unless one has a code of the edge or a code not in `codes` (the snapshot's): a defect, logged
    and refused `INTERNAL_ERROR`. Anything else is the reply; where `reply` is given, a result
    that is not of that type is a defect too."""

    def refused(*refusals: Refusal) -> DispatchResult:
        return DispatchResult(request_id=request_id, reply=None, refusals=refusals)

    def defect(found: list[str]) -> DispatchResult:
        log_event(
            "defect",
            level=logging.ERROR,
            request_id=request_id,
            operation=name,
            codes=list[JsonValue](found),
        )
        return refused(edge_refusal("INTERNAL_ERROR", name))

    if isinstance(out, Refusal):
        out = (out,)
    if isinstance(out, tuple) and out and all(isinstance(item, Refusal) for item in out):
        wrong = [r.code for r in out if r.code in EDGE_CODES or r.code not in codes]
        return defect(wrong) if wrong else refused(*out)
    if reply is not None and not isinstance(out, reply):
        return defect([type(out).__name__])
    return DispatchResult(request_id=request_id, reply=out, refusals=())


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
        self._verifier = verifier
        self._current = current
        self._earlier = earlier
        self._guards = guards
        self._wait = wait

    async def dispatch(
        self,
        name: str,
        mode: OperationMode,
        presented: Presented,
        fields: JsonValue,
        document: bytes | None,
    ) -> DispatchResult:
        """A5, `dispatch`: the checks in their order; the first refusal is the result. `fields` is
        the body as the binder read it, any JSON value: `parse` refuses one that is not an
        object, at its place in the order."""
        request_id, refused = accept_request_id(presented.request_id, name)
        if refused is not None:
            return DispatchResult(request_id=request_id, reply=None, refusals=(refused,))
        try:
            return await self._dispatch(request_id, name, mode, presented, fields, document)
        except Exception as error:
            refusal = fault_refusal(request_id, name, error)
            return DispatchResult(request_id=request_id, reply=None, refusals=(refusal,))

    async def _dispatch(
        self,
        request_id: str,
        name: str,
        mode: OperationMode,
        presented: Presented,
        fields: JsonValue,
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
            return refused(edge_refusal("KIND_NOT_ALLOWED", name, kind=kind))
        changed = self._compare_release(entry, call)
        if changed is not None:
            return refused(changed)
        try:
            request = parse(entry.request, fields, document, entry.document_field)
        except ParseError as error:
            return refused(parse_refusal(name, error))
        for guard in self._guards:
            refusal = await guard.allows(call, entry, request)
            if refusal is not None:
                return refused(refusal)
        out = await entry.handler(call, request)
        return check_handler_result(request_id, name, out, self._current.codes, entry.reply)

    def _compare_release(self, entry: OperationEntry, call: CallContext) -> Refusal | None:
        """A5, step 4: an act from a client of another release. A read is never compared
        (R-01-43)."""
        stated, current = call.client_release, self._current
        if entry.mode != "act" or stated is None or stated == current.release:
            return None
        old = self._earlier.get(stated)
        name = entry.name
        if old is None:
            if _release_sort_key(stated) > _release_sort_key(current.release):
                return edge_refusal(
                    "CLIENT_CONTRACT_CHANGED",
                    name,
                    reason="client_newer",
                    release=stated,
                    current=current.release,
                )
            return edge_refusal(
                "CLIENT_CONTRACT_CHANGED", name, reason="client_too_old", release=stated
            )
        before, now = old.entries.get(name), current.entries.get(name)
        if before is not None and now is not None and before.contract_hash != now.contract_hash:
            changes = _summarize_changes(changed_since(before, now))
            return edge_refusal("CLIENT_CONTRACT_CHANGED", name, reason="changed", changes=changes)
        return None

    async def dispatch_with_retry(
        self,
        name: str,
        mode: OperationMode,
        presented: Presented,
        fields: JsonValue,
        document: bytes | None,
    ) -> DispatchResult:
        """A6: `repeat_passing` over `dispatch`, the request id minted once, before the first
        try, so that every try carries it. A stated id, the empty one included, is passed on as
        given, and `dispatch` holds it to its form."""
        request_id = mint_request_id() if presented.request_id is None else presented.request_id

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
        request_id, refused = accept_request_id(presented.request_id, what)
        if refused is not None:
            return request_id, refused
        try:
            return request_id, await self._verifier.verify(presented, request_id, what)
        except Exception as error:
            return request_id, fault_refusal(request_id, what, error)
