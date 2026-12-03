"""06 section 18.4 drive outcomes and retry behavior on the real package stream."""

from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

import pytest
from temporalio import activity, workflow
from temporalio.client import Client, WorkflowFailureError
from temporalio.common import RetryPolicy
from temporalio.worker import Worker
from tests.acceptance.test_01_architecture import read_env

from mission_control.adapters.providers.deep_agents.checkpoint_store import config_for
from mission_control.adapters.providers.deep_agents.scripted_model import ScriptedChatModel
from mission_control.adapters.temporal.runtime.activities.drive_session_activity import registered
from mission_control.application.ports.faults import ServiceUnavailable
from mission_control.application.ports.provider_port import Composition
from mission_control.domain.engine.canonical_json import hash_bytes
from mission_control.domain.engine.sealed_plan import SealedPlan
from mission_control.domain.engine.session_wire import settlement
from mission_control.domain.launch.launch_types import StageStandIn, StandInItem, StandInOutput


@workflow.defn(name="conformance.persistent_provider_error", sandboxed=False)
class RetryWalk:
    @workflow.run
    async def run(self):
        await workflow.execute_activity(
            "conformance_provider_drive",
            start_to_close_timeout=timedelta(seconds=30),
            retry_policy=RetryPolicy(
                initial_interval=timedelta(milliseconds=100),
                maximum_attempts=2,
                non_retryable_error_types=["ProviderRefused", "ProviderDefect", "TurnUncertain"],
            ),
        )


async def prepare(fixture, session, reply, owes):
    unit = fixture.unit
    body = {
        "kind": "scripted",
        "scripts": {"default": {"replies": [reply], "when_exhausted": "stop"}},
    }
    outputs = (
        (StandInOutput(f"owed_{session}", "text", "text/plain", True, False, None, ()),)
        if owes
        else ()
    )
    cfg = StageStandIn(
        "provider:deep_agents",
        StandInItem("model:default@1", body),
        "Answer the question.",
        outputs,
    )
    plan = SealedPlan(unit.address, unit.attempt, (), hash_bytes(b"drive kinds"))
    spec = await fixture.adapter.materialize(
        cfg, Composition(cfg.instruction, (), None, 20000, plan.hash), None, unit, session
    )
    delivery = await fixture.adapter.deliver(spec, plan)
    ctx = fixture.context(cfg, session)
    ctx.delivery = delivery.document
    return spec, ctx


async def persistent_error(fixture, session, requests):
    spec, ctx = await prepare(fixture, session, {"fault": "provider_error", "times": 999}, True)
    attempts = []
    failures = []

    @registered
    async def conformance_provider_drive():
        attempt = activity.info().attempt
        attempts.append(attempt)
        ctx.driver = (1, attempt)
        previous = len(requests)
        try:
            await fixture.adapter.drive(spec.ref, spec, ctx)
        except ServiceUnavailable as exc:
            failures.append((attempt, len(requests) - previous, exc.reason))
            raise

    env = read_env()
    client = await Client.connect(
        env["MC_TEMPORAL_ADDRESS"], namespace=env["MC_TEMPORAL_NAMESPACE"]
    )
    queue = "conformance-provider-retry-" + uuid4().hex
    async with Worker(
        client, task_queue=queue, activities=[conformance_provider_drive], workflows=[RetryWalk]
    ):
        with pytest.raises(WorkflowFailureError):
            await client.execute_workflow(
                RetryWalk.run, id=queue, task_queue=queue, execution_timeout=timedelta(seconds=75)
            )
    assert attempts == [1, 2]
    assert failures == [(1, 3, "provider:deep_agents"), (2, 3, "provider:deep_agents")]
    rows = await fixture.entries(session)
    assert sorted(r.facts["try"] for r in rows if r.kind == "provider_status") == [1, 2, 3]
    assert not any(r.kind == "fault" and r.facts["kind"] == "declined" for r in rows)


async def verify_terminal_cut_short(fixture, session):
    spec, ctx = await prepare(fixture, session, {"text": "cut", "fault": "cut_short"}, True)
    write = ctx.record.open_and_close

    async def lose_worker(kind, *args, **kwargs):
        if kind == "fault":
            raise ConnectionAbortedError("lost before fault was recorded")
        return await write(kind, *args, **kwargs)

    with patch.object(ctx.record, "open_and_close", lose_worker):
        with pytest.raises(ConnectionAbortedError, match="lost before fault"):
            await fixture.adapter.drive(spec.ref, spec, ctx)
    config = config_for(spec.ref.handle["thread_id"])
    state = await spec.native.aget_state(config)
    assert not state.next
    assert state.values["messages"][-1].response_metadata["normalized_finish_reason"] == "length"
    assert not any(r.kind == "fault" for r in await fixture.entries(session))
    ctx.driver = (1, 2)
    with patch.object(spec.native, "astream", side_effect=AssertionError("model run again")):
        result = await fixture.adapter.drive(spec.ref, spec, ctx)
    assert (result.kind, result.end) == ("ended", "cut_short")
    (fault,) = [r for r in await fixture.entries(session) if r.kind == "fault"]
    assert fault.facts["kind"] == "cut_short" and fault.state == "closed"


async def verify_drive_kinds(fixture):
    base = 100000 + uuid4().int % 1000000000
    requests = []
    original = ScriptedChatModel._chunks

    def observe(model, messages):
        requests.append(tuple((type(m).__name__, repr(m.content)) for m in messages))
        yield from original(model, messages)

    with patch.object(ScriptedChatModel, "_chunks", observe):
        for index, (reply, end, owes) in enumerate(
            [
                ({"text": "done"}, "complete", False),
                ({"text": "cut", "fault": "cut_short"}, "cut_short", True),
                ({"text": "cannot", "fault": "refusal"}, "declined", True),
                ({"text": "cannot", "fault": "refusal"}, "declined", False),
                ({"text": "recovered", "fault": "rate_limit", "times": 2}, "complete", False),
            ]
        ):
            session = base + index
            spec, ctx = await prepare(fixture, session, reply, owes)
            before = len(requests)
            result = await fixture.adapter.drive(spec.ref, spec, ctx)
            assert (result.kind, result.end) == ("ended", end)
            assert settlement(ctx.outputs.owed(), end) == (end if owes else "complete")
            cfg = config_for(str(spec.ref.handle["thread_id"]))
            state = await spec.native.aget_state(cfg)
            if end == "declined" and owes:
                assert state.next == ("model",)
                assert len(requests) == before + 1
                ctx.driver = (1, 2)
                again = await fixture.adapter.drive(spec.ref, spec, ctx)
                assert (again.kind, again.end) == ("ended", "declined")
                assert len(requests) == before + 2
            rows = await fixture.entries(session)
            if end != "complete":
                faults = [r for r in rows if r.kind == "fault"]
                assert len(faults) == 1 and faults[0].facts["kind"] == end
            if reply.get("fault") == "rate_limit":
                status = [r for r in rows if r.kind == "provider_status"]
                assert [
                    (r.facts["try"], r.facts["status"], r.facts["cleared"]) for r in status
                ] == [(1, "rate_limited", False), (2, "rate_limited", True)]
                assert requests[before:] == [requests[before]] * 3
                assert not state.next
                assert any(m.content == "recovered" for m in state.values["messages"])
        await persistent_error(fixture, base + 5, requests)
        await verify_terminal_cut_short(fixture, base + 6)
    return [
        "complete",
        "cut_short",
        "declined_repeat",
        "declined_without_outputs",
        "rate_limit",
        "persistent_provider_error",
    ]
