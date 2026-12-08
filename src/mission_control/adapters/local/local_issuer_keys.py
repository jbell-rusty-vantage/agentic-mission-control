"""`LocalIssuerKeys`, the installation's own issuer of credentials (01, 7.5 and 5.8; FV-D134 PG-1).

It verifies a JSON Web Token signed with EdDSA (Ed25519) by a key of the set in the file
`MC_ISSUER_JWKS` names, and returns its claims only when five checks hold: the signature verifies,
`iss` is `MC_ISSUER`, `aud` is `mission-control`, `exp` is in the future, and `iat` is not more than
60 seconds in the future (a starting value). It is not a stand-in: the local issuer stays.

The issuer's key and its minting live here too, for the installer (7.9, steps 6 and 7): the private
key file `MC_ISSUER_KEY_FILE` holds one private JSON Web Key (OKP, Ed25519, with its `kid`), and the
key set holds its public half. It takes over the verification of today's `adapters/auth/jwt.py`,
which stays on the waiting list while its importers wait for their own steps.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, cast

from joserfc import jwt
from joserfc.errors import JoseError
from joserfc.jwk import KeySet, KeySetSerialization, OKPKey

from mission_control.application.edge.request_verifier import RefusedCredential, VerifiedClaims

AUDIENCE = "mission-control"
ALGORITHM = "EdDSA"
# How far in the future a credential's `iat` may be: a starting value; the measure is the largest
# clock difference seen between two hosts of one installation.
CLOCK_SKEW = timedelta(seconds=60)
_LONGEST_TOKEN = 16_384
_PRIVATE_PARTS = frozenset({"d", "p", "q", "dp", "dq", "qi", "oth", "k"})


def _public_key_set(document: Mapping[str, Any]) -> KeySet:
    keys = document.get("keys")
    if not isinstance(keys, list) or not 1 <= len(keys) <= 32:
        raise ValueError("the issuer's key set holds between 1 and 32 keys")
    for key in keys:
        if not isinstance(key, dict) or key.get("kty") != "OKP" or key.get("crv") != "Ed25519":
            raise ValueError("the issuer's key set holds Ed25519 keys only")
        if _PRIVATE_PARTS & key.keys():
            raise ValueError("the issuer's key set holds no private key material")
    return KeySet.import_key_set(cast(KeySetSerialization, dict(document)))


def _numeric(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def _acting_for(claims: Mapping[str, Any]) -> tuple[str, str] | None:
    """The `act` claim's issuer and subject; None when there is none. Raises ValueError when it
    is there and is not an object of two non-empty strings `iss` and `sub`."""
    if "act" not in claims:
        return None
    act = claims["act"]
    issuer = act.get("iss") if isinstance(act, dict) else None
    subject = act.get("sub") if isinstance(act, dict) else None
    if not isinstance(issuer, str) or not isinstance(subject, str) or not issuer or not subject:
        raise ValueError("the act claim is not an issuer and a subject")
    return (issuer, subject)


class LocalIssuerKeys:
    """`CredentialKeys` over the local issuer's public key set."""

    def __init__(self, key_set: Mapping[str, Any], issuer: str) -> None:
        self._keys = _public_key_set(key_set)
        self._issuer = issuer

    @classmethod
    def from_file(cls, path: Path, issuer: str) -> LocalIssuerKeys:
        """The key set of the file `MC_ISSUER_JWKS` names."""
        return cls(json.loads(path.read_text(encoding="utf-8")), issuer)

    def verify(self, token: str, now: datetime) -> VerifiedClaims | RefusedCredential:
        invalid = RefusedCredential("invalid")
        if not 1 <= len(token) <= _LONGEST_TOKEN:
            return invalid
        try:
            claims = jwt.decode(token, self._keys, algorithms=[ALGORITHM]).claims
        except (JoseError, ValueError, TypeError, KeyError):
            return invalid
        audience = claims.get("aud")
        audiences = audience if isinstance(audience, list) else [audience]
        subject = claims.get("sub")
        if claims.get("iss") != self._issuer or AUDIENCE not in audiences:
            return invalid
        if not isinstance(subject, str) or not subject:
            return invalid
        expires, issued = _numeric(claims.get("exp")), _numeric(claims.get("iat"))
        if expires is None or issued is None:
            return invalid
        moment = now.timestamp()
        if expires <= moment:
            return RefusedCredential("expired")
        if issued > moment + CLOCK_SKEW.total_seconds():
            return invalid
        try:
            acting_for = _acting_for(claims)
        except ValueError:
            return invalid
        binding = claims.get("pth")
        if binding is not None and (not isinstance(binding, str) or claims.get("typ") != "person"):
            return invalid
        return VerifiedClaims(
            issuer=self._issuer, subject=subject, acting_for=acting_for, page_binding=binding
        )


# --- The issuer's key and its minting, for the installer (7.9, steps 6 and 7) ----------------


def generate_issuer_key() -> dict[str, Any]:
    """A new Ed25519 key pair, as one private JSON Web Key with its `kid` (its thumbprint)."""
    key = OKPKey.generate_key("Ed25519")
    document = dict(key.as_dict(private=True))
    document["kid"] = key.thumbprint()
    return document


def public_key_set(private_key: Mapping[str, Any]) -> dict[str, Any]:
    """The JSON Web Key Set of the private key's public half, for the file `MC_ISSUER_JWKS`."""
    key = OKPKey.import_key(dict(private_key))
    public = dict(key.as_dict(private=False))
    public.update(
        {"kid": private_key.get("kid") or key.thumbprint(), "use": "sig", "alg": ALGORITHM}
    )
    return {"keys": [public]}


def read_issuer_key(path: Path) -> dict[str, Any]:
    """The private key of the file `MC_ISSUER_KEY_FILE` names."""
    document = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(document, dict) or document.get("kty") != "OKP" or "d" not in document:
        raise ValueError(f"{path.name}: not a private Ed25519 JSON Web Key")
    return document


def mint_credential(
    private_key: Mapping[str, Any],
    issuer: str,
    subject: str,
    issued_at: datetime,
    lifetime: timedelta,
    acting_for: tuple[str, str] | None = None,
) -> str:
    """A credential of the local issuer (5.8, the claims): `iss`, `sub`, `aud`, `iat`, `exp`, and
    `act` only for an agent that acts for a person."""
    key = OKPKey.import_key(dict(private_key))
    issued = issued_at.timestamp()
    claims: dict[str, Any] = {
        "iss": issuer,
        "sub": subject,
        "aud": AUDIENCE,
        "iat": issued,
        "exp": issued + int(lifetime.total_seconds()),
    }
    if acting_for is not None:
        claims["act"] = {"iss": acting_for[0], "sub": acting_for[1]}
    header = {"alg": ALGORITHM, "typ": "JWT", "kid": private_key.get("kid") or key.thumbprint()}
    return jwt.encode(header, claims, key, algorithms=[ALGORITHM])
