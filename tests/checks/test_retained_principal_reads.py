"""The retained HTTP and MCP mounts must re-read a live principal on every request."""

import asyncio
import json
from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastmcp.server.auth import AccessToken
from joserfc import jwt
from joserfc.jwk import OKPKey

from mission_control.adapters.auth.jwt import (
    ActorGrant,
    ApplicationAuthentication,
    MissionTokenVerifier,
)
from mission_control.application.edge.request_verifier import PrincipalRow
from mission_control.application.installations.registry import ApplicationBinding
from mission_control.bootstrap.api import bearer_authenticator
from mission_control.domain.coordinator.errors import CoordinatorDomainError
from mission_control.domain.surface.edge_types import PrincipalId, TenantId
from mission_control.interfaces.mcp.coordinator_auth import VerifiedAccessTokenPrincipalResolver


def test_live_principal_and_permission_caps_on_http_and_mcp(tmp_path: Path) -> None:
    tenant = TenantId(uuid4())
    active = PrincipalRow(PrincipalId(uuid4()), "agent", tenant, "fixture", False)
    rows = MagicMock()
    rows.by_subject = AsyncMock(return_value=active)
    key = OKPKey.generate_key("Ed25519")
    public = dict(key.as_dict(private=False), kid="fixture")
    jwks = tmp_path / "public.json"
    jwks.write_text(json.dumps({"keys": [public]}))
    binding = ApplicationBinding.seal(
        application_id="fixture",
        installation_id=uuid4(),
        binding_version="1",
        supabase_project_ref="fixture",
        database_secret_ref="FIXTURE_DB",
        accepted_issuers={"fixture-issuer"},
        accepted_audiences={"fixture-api"},
        required_component_version="1.0.0",
    )
    grant = ActorGrant(
        subject="reader",
        actor_id="obsolete-alias",
        tenant_ids={tenant},
        permissions={"catalog.read", "workflow_run.start"},
        sponsorship_refs={"historical-sponsor"},
        approval_refs={"historical-approval"},
    )
    config = ApplicationAuthentication(
        binding=binding,
        issuer="fixture-issuer",
        audience="fixture-api",
        public_jwks_file=jwks,
        algorithms={"EdDSA"},
        grants=(grant,),
    )
    token = jwt.encode(
        {"alg": "EdDSA", "kid": "fixture"},
        {
            "iss": config.issuer,
            "aud": config.audience,
            "sub": "reader",
            "exp": 200,
            "app_metadata": {"application_id": "fixture", "tenant_id": str(tenant)},
            "permissions": ["workflow.launch"],
            "roles": ["person"],
            "sponsorship_refs": ["forged"],
            "approval_refs": ["forged"],
        },
        key,
        algorithms=["EdDSA"],
    )
    authenticate = bearer_authenticator(MissionTokenVerifier((config,), rows, clock=lambda: 100))
    mcp = VerifiedAccessTokenPrincipalResolver(
        "fixture",
        authenticate,
        token_reader=lambda: AccessToken(
            token=token,
            client_id="fixture",
            scopes=["catalog.read", "workflow.launch"],
            claims={"permissions": ["workflow.launch"], "sponsorship_refs": ["forged"]},
        ),
    )

    async def check() -> None:
        http_actor = await authenticate("fixture", f"Bearer {token}")
        mcp_actor = await mcp.resolve(MagicMock())
        assert http_actor.kind == mcp_actor.kind == "agent"
        assert http_actor.actor.actor_id == mcp_actor.actor_id == str(active.id)
        assert http_actor.actor.permissions == mcp_actor.permissions == {"catalog.read"}
        assert not any(
            (
                http_actor.sponsorship_refs,
                http_actor.approval_refs,
                mcp_actor.sponsorship_refs,
                mcp_actor.approval_refs,
                mcp_actor.roles,
            )
        )
        for row in (
            replace(active, revoked=True),
            None,
            replace(active, application="another"),
            replace(active, tenant=TenantId(uuid4())),
            replace(active, kind="run"),
        ):
            rows.by_subject.return_value = row
            with pytest.raises(HTTPException) as http_error:
                await authenticate("fixture", f"Bearer {token}")
            assert http_error.value.status_code in (401, 403)
            with pytest.raises(CoordinatorDomainError):
                await mcp.resolve(MagicMock())
        assert rows.by_subject.await_count == 12
        rows.by_subject.assert_awaited_with(config.issuer, "reader")

    asyncio.run(check())
