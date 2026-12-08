"""The Request verifier (01, 7.5): what a caller presented, made into a call context, or refused.

It is the one verifier in front of every surface (R-01-51), and its only caller is the Operation
dispatcher (R-01-44). It hides which issuers are trusted, the signature check, the read of the
principal row across the tenant boundary, the revoked and expired cases, and the construction of the
subject, the actor chain and the authority. Every refusal is `UNAUTHENTICATED`, the same whatever
the case (invariant 2); the process's log tells the cases apart, in one JSON line with `event`
`credential_refused`, `request_id` and `reason`.

The three ports it asks for are declared here, the file of the module that asks for them. A fault a
port raises is not caught here: the dispatcher maps it (invariant 4).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol
from uuid import uuid5

from mission_control.application.edge.edge_codes import edge_refusal, log_event
from mission_control.domain.surface.edge_types import (
    Actor,
    CallContext,
    JsonValue,
    Presented,
    PrincipalId,
    PrincipalKind,
    Refusal,
    TenantId,
)


@dataclass(frozen=True)
class VerifiedClaims:
    """What a credential proves once its signature and expiry hold."""

    issuer: str
    subject: str
    acting_for: tuple[str, str] | None  # the issuer and subject of the person an agent acts for
    page_binding: str | None = None


@dataclass(frozen=True)
class RefusedCredential:
    """Why a token was not accepted; for the log only, never for the reply."""

    reason: Literal["invalid", "expired"]


@dataclass(frozen=True)
class PrincipalRow:
    """What `find_principal` returns (01, section 8)."""

    id: PrincipalId
    kind: PrincipalKind
    tenant: TenantId
    application: str  # joined from the tenant row
    revoked: bool
    operations: tuple[str, ...] | None = None


class CredentialKeys(Protocol):
    """22's port; at build step 1 the local issuer's keys (`LocalIssuerKeys`)."""

    def verify(self, token: str, now: datetime) -> VerifiedClaims | RefusedCredential: ...


class PrincipalReads(Protocol):
    """04's installation-scoped principal lookup (R-01-27)."""

    async def by_subject(self, issuer: str, subject: str) -> PrincipalRow | None: ...


class AuthorityResolver(Protocol):
    """What let this principal call at all; 22 replaces `OwnerAuthority` at step 3."""

    async def resolve(self, row: PrincipalRow, subject: PrincipalId) -> Mapping[str, JsonValue]: ...


class Clock(Protocol):
    """The time, given to the verifier: the expiry of a credential is read against it."""

    def now(self) -> datetime: ...


class RequestVerifier:
    def __init__(
        self,
        keys: CredentialKeys,
        principals: PrincipalReads,
        authority: AuthorityResolver,
        clock: Clock,
    ) -> None:
        self._keys = keys
        self._principals = principals
        self._authority = authority
        self._clock = clock

    def _refuse(self, request_id: str, what: str, reason: str) -> Refusal:
        log_event("credential_refused", request_id=request_id, reason=reason)
        return edge_refusal("UNAUTHENTICATED", what)

    async def verify(
        self, presented: Presented, request_id: str, what: str
    ) -> CallContext | Refusal:
        """A5, `verify`: at most two reads of a principal row and one of the authority
        (invariant 3). Each refusal is `UNAUTHENTICATED`, its `what` beginning with `what`."""
        if presented.token is None:
            return self._refuse(request_id, what, "missing")
        claims = self._keys.verify(presented.token, self._clock.now())
        if isinstance(claims, RefusedCredential):
            return self._refuse(request_id, what, claims.reason)
        row = await self._principals.by_subject(claims.issuer, claims.subject)
        if row is None:
            return self._refuse(request_id, what, "unknown_principal")
        if row.revoked:
            return self._refuse(request_id, what, "revoked")
        subject = row.id
        if claims.acting_for is not None:
            person = await self._principals.by_subject(*claims.acting_for)
            if (
                person is None
                or person.revoked
                or person.kind != "person"
                or person.tenant != row.tenant
            ):
                return self._refuse(request_id, what, "acting_for")
            subject = person.id
        if claims.page_binding is not None and (
            claims.page_binding != presented.page_binding
            or row.kind != "person"
            or row.operations is None
            or claims.acting_for is not None
        ):
            return self._refuse(request_id, what, "page_binding")
        if presented.transport == "page" and (row.kind != "person" or claims.page_binding is None):
            return self._refuse(request_id, what, "page_binding")
        authority = await self._authority.resolve(row, subject)
        if presented.transport == "page" and presented.asserted is not None:
            authority = {**authority, "passkey": str(presented.asserted), "act": request_id}
        return CallContext(
            tenant=row.tenant,
            application=row.application,
            subject=subject,
            actor_chain=(Actor(principal=row.id, kind=row.kind),),
            authority=authority,
            request_id=str(uuid5(row.id, request_id)) if row.operations is not None else request_id,
            transport=presented.transport,
            client_release=presented.client_release,
        )
