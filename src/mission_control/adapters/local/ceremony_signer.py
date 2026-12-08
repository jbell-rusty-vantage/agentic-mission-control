"""Sign short-lived purpose-bound ceremonies and page-bound person sessions."""

import hashlib
import re
import secrets
import time
from datetime import datetime
from typing import Any

from joserfc import jwt
from joserfc.errors import JoseError
from joserfc.jwk import OKPKey

from mission_control.application.edge.request_verifier import (
    CredentialKeys,
    RefusedCredential,
    VerifiedClaims,
)


class CeremonySigner:
    def __init__(self, issuer: str, key: dict[str, Any]) -> None:
        self.issuer = issuer
        self.key = OKPKey.import_key(key)
        self.kid = key.get("kid") or self.key.thumbprint()

    def sign(self, typ: str, claims: dict[str, Any], life: int) -> str:
        now = int(time.time())
        return jwt.encode(
            {"alg": "EdDSA", "typ": "JWT", "kid": self.kid},
            {
                **claims,
                "aud": "mission-control" if typ == "person" else "mission-control-ceremony",
                "iss": self.issuer,
                "typ": typ,
                "iat": now,
                "exp": now + life,
            },
            self.key,
            algorithms=["EdDSA"],
        )

    def state(self, purpose: str, target: str) -> str:
        return self.sign(
            "state",
            {"sub": "", "purpose": purpose, "for": target, "nonce": secrets.token_urlsafe(32)},
            300,
        )

    @staticmethod
    def challenge(state: str) -> bytes:
        return hashlib.sha256(state.encode("ascii")).digest()

    def read(self, token: str, typ: str, moment: float | None = None) -> dict[str, Any]:
        if not isinstance(token, str) or len(token) > 16384:
            raise ValueError("invalid ceremony")
        claims = jwt.decode(token, self.key, algorithms=["EdDSA"]).claims
        now = time.time() if moment is None else moment
        audience = "mission-control" if typ == "person" else "mission-control-ceremony"
        if (
            claims.get("iss") != self.issuer
            or claims.get("typ") != typ
            or claims.get("aud") != audience
            or claims.get("exp", 0) <= now
            or claims.get("iat", 0) > now + 60
        ):
            raise ValueError("invalid ceremony")
        return dict(claims)


class PageCredentialKeys:
    """Accept installation credentials and separately signed page-bound person sessions."""

    def __init__(self, installation: CredentialKeys, signer: CeremonySigner) -> None:
        self.installation = installation
        self.signer = signer

    def verify(self, token: str, now: datetime) -> VerifiedClaims | RefusedCredential:
        original = self.installation.verify(token, now)
        if isinstance(original, VerifiedClaims):
            return original
        try:
            claims = self.signer.read(token, "person", now.timestamp())
        except (JoseError, TypeError, KeyError, ValueError):
            return original
        subject, binding = claims.get("sub"), claims.get("pth")
        if (
            not isinstance(subject, str)
            or not subject
            or "act" in claims
            or not isinstance(binding, str)
            or not re.fullmatch("[0-9a-f]{64}", binding)
        ):
            return RefusedCredential("invalid")
        return VerifiedClaims(self.signer.issuer, subject, None, binding)
