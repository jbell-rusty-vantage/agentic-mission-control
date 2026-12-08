"""A scoped page session and the installation CLI authenticate with distinct keys."""

from datetime import UTC, datetime, timedelta

from mission_control.adapters.local.ceremony_signer import CeremonySigner, PageCredentialKeys
from mission_control.adapters.local.local_issuer_keys import (
    LocalIssuerKeys,
    generate_issuer_key,
    mint_credential,
    public_key_set,
)
from mission_control.application.edge.request_verifier import RefusedCredential, VerifiedClaims


def test_page_session_has_its_own_key_and_binding() -> None:
    issuer = "mc:disposable"
    now = datetime.now(UTC)
    install_key = generate_issuer_key()
    install = LocalIssuerKeys(public_key_set(install_key), issuer)
    signer = CeremonySigner(issuer, generate_issuer_key())
    sessions = PageCredentialKeys(install, signer)
    binding = "a" * 64

    page = signer.sign("person", {"sub": "Ada", "pth": binding}, 60)
    assert sessions.verify(page, now) == VerifiedClaims(issuer, "Ada", None, binding)
    assert isinstance(install.verify(page, now), RefusedCredential)
    assert isinstance(sessions.verify(signer.state("sign-in", "page"), now), RefusedCredential)
    assert isinstance(
        sessions.verify(signer.sign("person", {"sub": "Ada"}, 60), now), RefusedCredential
    )
    cli = mint_credential(install_key, issuer, "agent", now, timedelta(minutes=1))
    assert sessions.verify(cli, now) == VerifiedClaims(issuer, "agent", None)
