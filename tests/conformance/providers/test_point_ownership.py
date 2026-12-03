from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4, uuid5

import pytest
from tests.conformance.providers.test_scripted_submission import case

from mission_control.adapters.postgres.wrappers import reads
from mission_control.application.ports.provider_port import PointHandle, ProviderRefused


@pytest.mark.parametrize(
    "mismatch", ["none", "tenant_id", "run_id", "unit_address", "attempt", "missing"]
)
async def test_resume_validates_source_before_copy(monkeypatch, mismatch):
    sample = case([{"text": "ok"}])
    sample.store.pool = object()
    spec = await sample.adapter.materialize(sample.cfg, sample.comp, None, sample.unit, 1)
    point = PointHandle(
        "provider_checkpoint",
        {"thread_id": "existing-fork", "checkpoint_id": "its-child", "checkpoint_ns": ""},
        None,
    )
    unit = spec.unit
    owner = {
        "tenant_id": unit.tenant,
        "run_id": unit.run_id,
        "unit_address": unit.address,
        "attempt": unit.attempt,
        "session": 2,
    }
    if mismatch in owner:
        owner[mismatch] = {
            "tenant_id": uuid4(),
            "run_id": uuid4(),
            "unit_address": "other",
            "attempt": 9,
        }[mismatch]
    lookup = AsyncMock(return_value=[] if mismatch == "missing" else [SimpleNamespace(**owner)])
    monkeypatch.setattr(reads, "provider_checkpoint_get", lookup)
    copy = AsyncMock()
    monkeypatch.setattr(sample.adapter, "_copy", copy)
    if mismatch == "none":
        ref = await sample.adapter.resume_at(spec, point, fork=False)
        assert ref.session == 2 and {k: ref.handle[k] for k in point.handle} == point.handle
        fork = await sample.adapter.resume_at(spec, point, fork=True)
        assert fork.handle["thread_id"] == str(
            uuid5(unit.run_id, "scan/attempt:1/session:1/fork:its-child")
        )
        copied_source, copied_target, checkpoint = copy.await_args.args
        assert copied_source.unit == ref.unit and copied_source.session == ref.session
        assert (
            copied_source.handle == point.handle
            and copied_target == fork
            and checkpoint == "its-child"
        )
        again = await sample.adapter.resume_at(spec, point, fork=True)
        assert again.handle["thread_id"] == fork.handle["thread_id"]
        assert again.handle["selection_id"] != fork.handle["selection_id"]
    else:
        for fork in (False, True):
            with pytest.raises(ProviderRefused) as failure:
                await sample.adapter.resume_at(spec, point, fork=fork)
            assert failure.value.code == "POINT_NOT_OF_UNIT"
        copy.assert_not_awaited()
    _, scope, thread, ns, checkpoint = lookup.await_args.args
    assert (scope.tenant, scope.application, thread, ns, checkpoint) == (
        unit.tenant,
        unit.application,
        "existing-fork",
        "",
        "its-child",
    )
