"""An ES256 software authenticator for the local acceptance walk (chapter 22, §7.11)."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import struct
from dataclasses import dataclass
from uuid import UUID

import cbor2
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


@dataclass
class SoftwarePasskey:
    origin: str
    person: UUID
    key: ec.EllipticCurvePrivateKey
    credential_id: bytes
    counter: int = 0

    @classmethod
    def new(cls, origin: str, person: UUID) -> SoftwarePasskey:
        return cls(origin, person, ec.generate_private_key(ec.SECP256R1()), os.urandom(32))

    def response(self, options, register=False):
        method = "create" if register else "get"
        client = json.dumps(
            {
                "type": "webauthn." + method,
                "challenge": options["challenge"],
                "origin": self.origin,
                "crossOrigin": False,
            },
            separators=(",", ":"),
        ).encode()
        rp = options["rp"]["id"] if register else options["rpId"]
        rp_hash = hashlib.sha256(rp.encode()).digest()
        self.counter += 1
        auth = rp_hash + bytes([0x45 if register else 0x05]) + struct.pack(">I", self.counter)
        if register:
            public = self.key.public_key().public_numbers()
            cose = cbor2.dumps(
                {1: 2, 3: -7, -1: 1, -2: public.x.to_bytes(32), -3: public.y.to_bytes(32)}
            )
            auth += (
                bytes(16) + struct.pack(">H", len(self.credential_id)) + self.credential_id + cose
            )
            response = {
                "attestationObject": b64(
                    cbor2.dumps({"fmt": "none", "attStmt": {}, "authData": auth})
                )
            }
        else:
            signature = self.key.sign(
                auth + hashlib.sha256(client).digest(), ec.ECDSA(hashes.SHA256())
            )
            response = {
                "authenticatorData": b64(auth),
                "signature": b64(signature),
                "userHandle": b64(self.person.bytes),
            }
        return {
            "id": b64(self.credential_id),
            "rawId": b64(self.credential_id),
            "type": "public-key",
            "response": {**response, "clientDataJSON": b64(client)},
            "clientExtensionResults": {},
        }
