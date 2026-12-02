"""Resolve an MCP caller through the same current principal lookup as HTTP."""

from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime

from fastapi import HTTPException
from fastmcp import Context
from fastmcp.server.auth import AccessToken
from fastmcp.server.dependencies import get_access_token

from mission_control.domain.coordinator.errors import CoordinatorDomainError, CoordinatorErrorCode
from mission_control.interfaces.mcp.coordinator_server import CoordinatorPrincipal
from mission_control.interfaces.mcp.operator_server import BearerAuthenticator, operator_principal


class VerifiedAccessTokenPrincipalResolver:
    def __init__(
        self,
        application_id: str,
        authenticate: BearerAuthenticator,
        *,
        token_reader: Callable[[], AccessToken | None] = get_access_token,
    ) -> None:
        self.application_id = application_id
        self.authenticate = authenticate
        self.token_reader = token_reader

    async def resolve(self, _context: Context) -> CoordinatorPrincipal:
        token = self.token_reader()
        if token is None or (
            token.expires_at is not None and token.expires_at <= datetime.now(UTC).timestamp()
        ):
            raise CoordinatorDomainError(
                CoordinatorErrorCode.UNAUTHENTICATED, "an authenticated bearer is required"
            )
        try:
            principal = await self.authenticate(self.application_id, f"Bearer {token.token}")
        except HTTPException as error:
            code = {
                401: CoordinatorErrorCode.UNAUTHENTICATED,
                403: CoordinatorErrorCode.FORBIDDEN,
                503: CoordinatorErrorCode.DEPENDENCY_UNAVAILABLE,
            }.get(error.status_code)
            if code is None:
                raise
            raise CoordinatorDomainError(code, "the principal could not be verified") from None
        actor = operator_principal(principal)
        if token.scopes:
            return replace(actor, permissions=actor.permissions.intersection(token.scopes))
        return actor
