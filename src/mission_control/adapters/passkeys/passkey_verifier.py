"""Origin-bound WebAuthn registration and user-verified assertions."""

import json
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.authentication.verify_authentication_response import VerifiedAuthentication
from webauthn.helpers.cose import COSEAlgorithmIdentifier as Algorithm
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)
from webauthn.registration.verify_registration_response import VerifiedRegistration

ALGORITHMS = [Algorithm.ECDSA_SHA_256, Algorithm.RSASSA_PKCS1_v1_5_SHA_256]


class PasskeyVerifier:
    def __init__(self, origin: str) -> None:
        url = urlsplit(origin)
        if (
            not url.hostname
            or url.username
            or url.password
            or url.query
            or url.fragment
            or url.path
            or (url.scheme != "https" and (url.scheme != "http" or url.hostname != "localhost"))
        ):
            raise ValueError("WebAuthn requires a configured HTTPS origin or http://localhost")
        self.origin, self.rp = origin, url.hostname

    def enrol_options(self, person: UUID, name: str, challenge: bytes) -> dict[str, Any]:
        return dict(
            json.loads(
                options_to_json(
                    generate_registration_options(
                        rp_id=self.rp,
                        rp_name="Mission Control",
                        user_id=person.bytes,
                        user_name=name,
                        challenge=challenge,
                        timeout=120000,
                        supported_pub_key_algs=ALGORITHMS,
                        authenticator_selection=AuthenticatorSelectionCriteria(
                            resident_key=ResidentKeyRequirement.REQUIRED,
                            require_resident_key=True,
                            user_verification=UserVerificationRequirement.REQUIRED,
                        ),
                    )
                )
            )
        )

    def assertion_options(
        self, challenge: bytes, credential: bytes | None = None
    ) -> dict[str, Any]:
        return dict(
            json.loads(
                options_to_json(
                    generate_authentication_options(
                        rp_id=self.rp,
                        challenge=challenge,
                        timeout=120000,
                        allow_credentials=[PublicKeyCredentialDescriptor(id=credential)]
                        if credential
                        else [],
                        user_verification=UserVerificationRequirement.REQUIRED,
                    )
                )
            )
        )

    def register(self, credential: dict[str, Any], challenge: bytes) -> VerifiedRegistration:
        return verify_registration_response(
            credential=credential,
            expected_rp_id=self.rp,
            expected_origin=self.origin,
            expected_challenge=challenge,
            supported_pub_key_algs=ALGORITHMS,
            require_user_verification=True,
        )

    def verify(
        self, credential: dict[str, Any], challenge: bytes, public_key: bytes, counter: int
    ) -> VerifiedAuthentication:
        return verify_authentication_response(
            credential=credential,
            expected_rp_id=self.rp,
            expected_origin=self.origin,
            expected_challenge=challenge,
            credential_public_key=public_key,
            credential_current_sign_count=counter,
            require_user_verification=True,
        )
