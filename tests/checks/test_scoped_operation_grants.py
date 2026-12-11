"""Defect: a scoped principal reaches an operation handler outside its persisted grant."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from tests.tables.operation_dispatcher.test_operation_dispatcher_table import Seen, build_registry

from mission_control.application.edge.operation_dispatcher import OperationDispatcher
from mission_control.application.edge.scoped_principal_grants import ScopedPrincipalGrants
from mission_control.domain.surface.edge_types import Actor, CallContext, Presented


@pytest.mark.asyncio
@pytest.mark.parametrize("surface", ["api", "mcp", "cli"])
async def test_scoped_operation_guard_at_dispatch(surface):
    grants = ScopedPrincipalGrants()
    agent = Actor("coordinator", "agent")
    authority = await grants.resolve(SimpleNamespace(operations=("orient",)), "owner")
    call = CallContext("tenant", "local", "owner", (agent,), authority, "request", surface, None)
    verifier = AsyncMock()
    verifier.verify.return_value = call
    seen = Seen()
    registry = build_registry([{"name": "orient"}, {"name": "submit", "mode": "act"}], seen, {})
    dispatcher = OperationDispatcher(
        registry, verifier, registry.snapshot("dev", []), {}, (grants,)
    )
    presented = Presented("token", surface, None, None)

    denied = await dispatcher.dispatch_with_retry("submit", "act", presented, {}, None)
    assert [f.code for f in denied.refusals] == ["KIND_NOT_ALLOWED"] and seen.calls == 0
    allowed = await dispatcher.dispatch_with_retry("orient", "read", presented, {}, None)
    assert allowed.reply is not None and seen.calls == 1
