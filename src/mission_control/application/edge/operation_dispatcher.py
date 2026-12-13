"""Carry a request from a surface through its checks to the bound operation.

The dispatcher verifies the caller, resolves the published operation and checks its
contract before a handler can run. It maps faults and retries passing failures.
Local dispatch shares the result and fault checks.

Spec: 01, 7.6 and A5-A6. SD-11, SD-45, SD-148, SD-172.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Collection, Mapping
from dataclasses import replace
from typing import Protocol

from mission_control.application.edge.edge_codes import (
    EDGE_CODES,
    edge_refusal,
    fault_refusal,
    log_event,
)
from mission_control.application.edge.repeat_passing import repeat_passing
from mission_control.application.edge.request_parse import (
    ParseError,
    accept_request_id,
    mint_request_id,
    parse_checked,
    parse_refusal,
)
from mission_control.application.edge.request_verifier import RequestVerifier
from mission_control.domain.surface.compatibility import (
    RECOVERY_MINIMUM,
    changed_since,
    recovery_controls,
)
from mission_control.domain.surface.edge_types import (
    CallContext,
    DispatchResult,
    JsonValue,
    OperationMode,
    Presented,
    Refusal,
    Refused,
    RegistrySnapshot,
    Transport,
)
from mission_control.domain.surface.materialize import BoundOperation, Operations
from mission_control.domain.surface.operation_registry import version_triple

# Release change explanations fit within the edge refusal text budget.
_WHY_LONGEST = 500


class Guard(Protocol):
    """A check another specification registers; it can only refuse (R-01-57)."""

    async def allows(
        self, call: CallContext, operation: BoundOperation, request: object
    ) -> Refusal | None:
        """Return a refusal when the verified caller cannot proceed."""
        ...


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


def check_handler_result(
    request_id: str,
    name: str,
    result: object,
    codes: Collection[str],
    reply: type | None = None,
) -> DispatchResult:
    """A5, step 7: a handler's result. A refusal, or a tuple of one or more, is the result,
    unless one has a code of the edge or a code not in `codes`: a defect, logged and refused
    `INTERNAL_ERROR`. `codes` is what the caller may be told: the operation's own declared
    refusals (decision 5), or for a local read the snapshot's codes. Anything else is the reply;
    where `reply` is given, a result that is not of that type is a defect too."""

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

    if isinstance(result, Refusal):
        result = (result,)
    if isinstance(result, tuple) and result and all(isinstance(item, Refusal) for item in result):
        wrong = [
            refusal.code
            for refusal in result
            if refusal.code in EDGE_CODES or refusal.code not in codes
        ]
        return defect(wrong) if wrong else refused(*result)
    if reply is not None and not isinstance(result, reply):
        return defect([type(result).__name__])
    return DispatchResult(request_id=request_id, reply=result, refusals=())


class OperationDispatcher:
    """Check a request before dispatch and validate the handler's answer.

    Used by: API, MCP and Socket.IO binders, and the person pages.
    Calls: RequestVerifier, registered guards and bound handlers.
    Spec: 01, 7.6 and A5-A6.
    """

    def __init__(
        self,
        operations: Operations,
        verifier: RequestVerifier,
        earlier: Mapping[str, RegistrySnapshot],
        guards: tuple[Guard, ...],
        *,
        wait: Callable[[float], Awaitable[None]] | None = None,
        production: bool = True,
        read_contract: Callable[[], Awaitable[str | None]] | None = None,
    ) -> None:
        """Bind the operations and the checks that run before their handlers.

        Args:
            operations: The bound operations and the snapshot they publish.
            verifier: Establishes each caller.
            earlier: Earlier releases' snapshots, by release, for `CLIENT_CONTRACT_CHANGED`.
            guards: Checks other specifications register; each can only refuse.
            wait: How a passing fault is waited out between tries (tests give their own).
            read_contract: Read the live control store only for a version-dependent action.
            production: Whether the installation is marked for production; outside it a
                `self_outside_production` need lets a person as themself meet `fresh_passkey`.
        """
        self._operations = operations
        self._verifier = verifier
        self._earlier = earlier
        self._guards = guards
        self._wait = wait
        self._production = production
        self._read_contract = read_contract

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
        except Refused as rejection:
            return DispatchResult(request_id=request_id, reply=None, refusals=rejection.refusals)
        except Exception as error:
            refusal = fault_refusal(request_id, name, error)
            return DispatchResult(request_id=request_id, reply=None, refusals=(refusal,))

    async def _dispatch(
        self, request_id: str, name: str, mode: OperationMode,
        presented: Presented, fields: JsonValue, document: bytes | None,
    ) -> DispatchResult:  # fmt: skip
        """Run the dispatch checks in order and call the handler once they pass."""
        call = await self._verify_caller(presented, request_id, name)
        operation = self._resolve_operation(name, mode, presented.transport)
        self._check_caller_may_call(operation, call, presented.transport)
        call = call.for_operation(operation.name)
        self._check_client_release(operation, call)
        request = self._parse_request(operation, fields, document)
        self._check_needs_of_kind(operation, call, request)
        await self._run_guards(call, operation, request)
        return await self._run_handler(request_id, operation, call, request)

    async def _verify_caller(self, presented: Presented, request_id: str, name: str) -> CallContext:
        """Establish the caller's identity and authority."""
        call = await self._verifier.verify(presented, request_id, name)
        if isinstance(call, Refusal):
            raise Refused(call)
        return call

    def _resolve_operation(
        self, name: str, mode: OperationMode, transport: Transport
    ) -> BoundOperation:
        """Find an operation that serves the requested mode and transport."""
        operation = self._operations.by_name.get(name)
        if operation is None:
            raise Refused(edge_refusal("OPERATION_UNKNOWN", name, reason="no_such_name"))
        if operation.facts.mode != mode:
            raise Refused(edge_refusal("OPERATION_UNKNOWN", name, reason="wrong_mode"))
        if transport not in operation.facts.surfaces:
            raise Refused(edge_refusal("OPERATION_UNKNOWN", name, reason="not_on_transport"))
        return operation

    def _check_caller_may_call(
        self, operation: BoundOperation, call: CallContext, transport: Transport
    ) -> None:
        """Check the caller's kind, then what the spec `needs` of the caller."""
        facts = operation.facts
        kind = call.actor_chain[-1].kind
        if facts.person_only and kind != "person":
            raise Refused(edge_refusal("PERSON_ONLY", facts.name))
        if kind not in facts.principals or (kind == "service" and transport != "api"):
            raise Refused(edge_refusal("KIND_NOT_ALLOWED", facts.name, kind=kind))
        self._check_needs(operation, call, operation.spec.needs)

    def _check_needs(
        self, operation: BoundOperation, call: CallContext, needs: tuple[str, ...]
    ) -> None:
        """Refuse a caller that does not meet what the spec `needs` (`Need`), in this order:
        the tenant's owner, a person as themself, a fresh passkey confirmation on the page."""
        name = operation.name
        if "owner" in needs and not call.authority_reader.is_owner:
            raise Refused(
                edge_refusal(
                    "PERSON_ONLY", name, reason="not_tenant_owner", remedy_key="ask_tenant_owner"
                )
            )
        if "self" in needs and not call.is_self:
            raise Refused(
                edge_refusal("PERSON_ONLY", name, reason="not_self", remedy_key="ask_the_person")
            )
        if "fresh_passkey" in needs and not call.has_fresh_passkey:
            outside_production = (
                "self_outside_production" in needs
                and not self._production
                and call.transport == "api"
                and call.is_self
            )
            if not outside_production:
                raise Refused(edge_refusal("CONFIRMATION_REQUIRED", name))

    def _check_needs_of_kind(
        self, operation: BoundOperation, call: CallContext, request: object
    ) -> None:
        """The needs the spec adds for the request's `kind` (`needs_by_kind`), once it is read."""
        kind = getattr(request, "kind", None)
        if isinstance(kind, str) and kind in operation.spec.needs_by_kind:
            self._check_needs(operation, call, operation.spec.needs_by_kind[kind])

    def _check_client_release(self, operation: BoundOperation, call: CallContext) -> None:
        """Require compatible release facts for an act."""
        stated, current = call.client_release, self._operations.snapshot
        if operation.facts.mode != "act" or stated is None or stated == current.release:
            return
        old = self._earlier.get(stated)
        name = operation.name
        if old is None:
            if _release_sort_key(stated) > _release_sort_key(current.release):
                raise Refused(
                    edge_refusal(
                        "CLIENT_CONTRACT_CHANGED",
                        name,
                        reason="client_newer",
                        release=stated,
                        current=current.release,
                    )
                )
            raise Refused(
                edge_refusal(
                    "CLIENT_CONTRACT_CHANGED", name, reason="client_too_old", release=stated
                )
            )
        before, now = old.entries.get(name), operation.facts
        if before is not None and before.contract_hash != now.contract_hash:
            changes = _summarize_changes(changed_since(before, now))
            raise Refused(
                edge_refusal("CLIENT_CONTRACT_CHANGED", name, reason="changed", changes=changes)
            )

    def _parse_request(
        self, operation: BoundOperation, fields: JsonValue, document: bytes | None
    ) -> object:
        """Read the request against its declared type, document field and limits."""
        try:
            return parse_checked(
                operation.spec.request,
                fields,
                document,
                operation.facts.document_field,
                operation.constraints,
            )
        except ParseError as error:
            raise Refused(parse_refusal(operation.name, error)) from None

    async def _run_guards(
        self, call: CallContext, operation: BoundOperation, request: object
    ) -> None:
        """Stop at the first refusal from a registered guard."""
        for guard in self._guards:
            refusal = await guard.allows(call, operation, request)
            if refusal is not None:
                raise Refused(refusal)

        if operation.name in RECOVERY_MINIMUM:
            version = await self._read_contract() if self._read_contract else None
            if operation.name not in recovery_controls(version):
                raise Refused(
                    edge_refusal(
                        "OPERATION_UNKNOWN",
                        operation.name,
                        reason="no_such_name",
                        why_key="unsupported_control",
                        version=version or "unknown",
                        minimum=".".join(map(str, RECOVERY_MINIMUM[operation.name])),
                    )
                )

    async def _run_handler(
        self, request_id: str, operation: BoundOperation, call: CallContext, request: object
    ) -> DispatchResult:
        """Call the bound method, map expected failures and validate its answer.

        A refusal whose code the spec does not declare is a defect (PROPOSAL decision 5): the
        spec's own list, never the edge's codes, which a handler must not return.
        """
        handler = operation.handler
        if handler is None:
            raise RuntimeError(f"{operation.name} has no bound handler")
        domain = operation.domain
        try:
            result: object = await handler(call, request)
        except Refused as refused:
            result = refused.refusals
        except domain.error_types as error:
            if domain.to_refusal is None:
                raise
            result = domain.to_refusal(error)
        return check_handler_result(
            request_id,
            operation.name,
            result,
            operation.own_refuses,
            operation.spec.reply,
        )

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
