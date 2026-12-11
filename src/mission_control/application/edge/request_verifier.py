"""The Request verifier (01, 7.5): what a caller presented, made into a call context, or refused.

It is the one verifier in front of every surface (R-01-51), and its only caller is the Operation
dispatcher (R-01-44). It hides which issuers are trusted, the signature check, the read of the
principal row across the tenant boundary, the revoked and expired cases, and the construction of the
subject, the actor chain and the authority. Every refusal is `UNAUTHENTICATED`, the same whatever
the case (invariant 2); the process's log tells the cases apart, in one JSON line with `event`
`credential_refused`, `request_id` and `reason`.

The ports and clock are declared here. The dispatcher maps faults raised by a port.

Spec: 01, 7.5 and A5.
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

    def verify(self, token: str, now: datetime) -> VerifiedClaims | RefusedCredential:
        """Verify the credential and return its claims or the reason it failed."""
        ...


class PrincipalReads(Protocol):
    """04's installation-scoped principal lookup (R-01-27)."""

    async def by_subject(self, issuer: str, subject: str) -> PrincipalRow | None:
        """Read the installation principal for the issuer and subject."""
        ...


class AuthorityResolver(Protocol):
    """What let this principal call at all; 22 replaces `OwnerAuthority` at step 3."""

    async def resolve(self, row: PrincipalRow, subject: PrincipalId) -> Mapping[str, JsonValue]:
        """Read the authority carried by this caller for the represented subject."""
        ...


class Clock(Protocol):
    """The time, given to the verifier: the expiry of a credential is read against it."""

    def now(self) -> datetime:
        """Read the time used to verify credential expiry."""
        ...


class _NotAccepted(Exception):
    """Carry the reason a credential or represented person failed verification."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class RequestVerifier:
    """Verify credentials and resolve a caller's identity, subject and authority."""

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
        """Resolve the caller using at most two principal reads and one authority read."""
        try:
            claims = self._read_claims(presented)
            caller = await self._load_caller(claims)
            subject = await self._resolve_acting_for(claims, caller)
            self._check_page_binding(claims, caller, presented)
        except _NotAccepted as refused:
            return self._refuse(request_id, what, refused.reason)
        return await self._call_context(caller, subject, presented, request_id)

    def _read_claims(self, presented: Presented) -> VerifiedClaims:
        """Verify the presented token against the current time and trusted keys."""
        if presented.token is None:
            raise _NotAccepted("missing")
        claims = self._keys.verify(presented.token, self._clock.now())
        if isinstance(claims, RefusedCredential):
            raise _NotAccepted(claims.reason)
        return claims

    async def _load_caller(self, claims: VerifiedClaims) -> PrincipalRow:
        """Read the credential's principal and check that it is still active."""
        caller = await self._principals.by_subject(claims.issuer, claims.subject)
        if caller is None:
            raise _NotAccepted("unknown_principal")
        if caller.revoked:
            raise _NotAccepted("revoked")
        return caller

    async def _resolve_acting_for(
        self, claims: VerifiedClaims, caller: PrincipalRow
    ) -> PrincipalId:
        """Resolve a represented person in the caller's tenant, if named."""
        if claims.acting_for is None:
            return caller.id
        person = await self._principals.by_subject(*claims.acting_for)
        if (
            person is None
            or person.revoked
            or person.kind != "person"
            or person.tenant != caller.tenant
        ):
            raise _NotAccepted("acting_for")
        return person.id

    def _check_page_binding(
        self, claims: VerifiedClaims, caller: PrincipalRow, presented: Presented
    ) -> None:
        """Check that a page credential belongs to this person's session."""
        if claims.page_binding is not None and (
            claims.page_binding != presented.page_binding
            or caller.kind != "person"
            or caller.operations is None
            or claims.acting_for is not None
        ):
            raise _NotAccepted("page_binding")
        if presented.transport == "page" and (
            caller.kind != "person" or claims.page_binding is None
        ):
            raise _NotAccepted("page_binding")

    async def _call_context(
        self, row: PrincipalRow, subject: PrincipalId, presented: Presented, request_id: str
    ) -> CallContext:
        """Read authority and bind the call to its request and transport."""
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
