"""Defect: one throttled deployment read ended the installed worker before its first unit."""

from types import SimpleNamespace

import pytest
from temporalio.service import RPCError, RPCStatusCode

from mission_control.adapters.temporal.runtime.worker_composition import promote_build


class Routing:
    def __init__(self, throttles=0, *, after_write=False, status=RPCStatusCode.RESOURCE_EXHAUSTED):
        self.reads = 0
        self.writes = 0
        self.current = "prior"
        self.throttles = throttles
        self.after_write = after_write
        self.status = status

    async def describe_worker_deployment(self, request):
        assert (request.namespace, request.deployment_name) == ("lab", "mc-disposable")
        self.reads += 1
        if self.reads <= self.throttles:
            raise RPCError("read", self.status, b"")
        version = SimpleNamespace(build_id=self.current)
        routing = SimpleNamespace(current_deployment_version=version)
        return SimpleNamespace(worker_deployment_info=SimpleNamespace(routing_config=routing))

    async def set_worker_deployment_current_version(self, request):
        assert (request.namespace, request.deployment_name) == ("lab", "mc-disposable")
        self.writes += 1
        self.current = request.build_id
        if self.after_write:
            raise RPCError("write", self.status, b"")

    async def route(self):
        client = SimpleNamespace(namespace="lab", identity="worker", workflow_service=self)
        await promote_build(client, "disposable", "pinned")


@pytest.mark.parametrize(("reads", "after_write"), [(1, False), (0, True)])
async def test_rechecks_routing_after_throttling(reads, after_write):
    route = Routing(reads, after_write=after_write)
    await route.route()
    assert (route.current, route.reads, route.writes) == ("pinned", 2, 1)


@pytest.mark.parametrize(
    ("status", "reads"),
    [(RPCStatusCode.PERMISSION_DENIED, 1), (RPCStatusCode.RESOURCE_EXHAUSTED, 4)],
)
async def test_denial_or_persistent_throttling_stops(status, reads):
    route = Routing(12, status=status)
    with pytest.raises(RPCError) as failure:
        await route.route()
    assert failure.value.status == status
    assert (route.reads, route.writes) == (reads, 0)
