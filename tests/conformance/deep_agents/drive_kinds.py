"""06 section 18.4 drive outcomes and retry behavior on the real package stream."""

from datetime import timedelta
from importlib.metadata import version
from pathlib import Path
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from temporalio import activity, workflow
from temporalio.client import Client
from temporalio.worker import Worker
from tests.acceptance.test_01_architecture import read_env
from tests.conformance.agent_configuration import catalog_item, worker_config
from tests.conformance.deep_agents.cell_evidence import (
    EVIDENCE,
    ROOT,
    SUITES,
    verify_report,
    write_document,
)

from mission_control.adapters.postgres.postgres_run_ledger import PostgresRunLedger
from mission_control.adapters.providers.deep_agents.checkpoint_store import config_for
from mission_control.adapters.providers.deep_agents.scripted_model import ScriptedChatModel
from mission_control.adapters.temporal.runtime.activities.drive_session_activity import (
    SessionActivityRegistrations,
)
from mission_control.adapters.temporal.runtime.workflows.agent_unit import AgentUnitWorkflow
from mission_control.application.authoring.provider_source import read_provider_table
from mission_control.application.engine.session_activities import SessionActivities
from mission_control.application.engine.unit_services import UnitServices
from mission_control.application.ports.faults import ServiceUnavailable
from mission_control.application.ports.provider_port import Composition
from mission_control.domain.agents.agent_configuration import ConfigOutput, standing_text
from mission_control.domain.engine.canonical_json import hash_bytes
from mission_control.domain.engine.sealed_plan import SealedPlan
from mission_control.domain.engine.session_wire import DriveOutcome, SessionState, settlement
from mission_control.domain.engine.unit_wire import UnitGate


@workflow.defn(name="conformance.persistent_provider_error", sandboxed=False)
class RetryWalk:
    @workflow.run
    async def run(self, state: SessionState) -> DriveOutcome:
        return await AgentUnitWorkflow().drive(state, repairs=0)


async def prepare(fixture, session, reply, owes, *later_replies):
    unit = fixture.unit
    body = {
        "kind": "scripted",
        "scripts": {"default": {"replies": [reply, *later_replies], "when_exhausted": "stop"}},
    }
    outputs = (
        (ConfigOutput(f"owed_{session}", "text", "text/plain", True, False, None, ()),)
        if owes
        else ()
    )
    cfg = worker_config(
        "provider:deep_agents",
        catalog_item("model:default@1", body),
        "Answer the question.",
        outputs,
    )
    plan = SealedPlan(unit.address, unit.attempt, (), hash_bytes(b"drive kinds"))
    spec = await fixture.adapter.materialize(
        cfg, Composition(standing_text(cfg), (), None, 20000, plan.hash), None, unit, session
    )
    delivery = await fixture.adapter.deliver(spec, plan)
    ctx = fixture.context(cfg, session)
    ctx.delivery = delivery.document
    return spec, ctx


async def persistent_error(fixture, session, requests):
    spec, ctx = await prepare(fixture, session, {"fault": "provider_error", "times": 999}, True)
    env = read_env()
    cfg = spec.native.mc_config
    units = UnitServices(PostgresRunLedger(fixture.pool), fixture.recorder)
    sessions = SessionActivities(
        {spec.pin.provider: fixture.adapter},
        units,
        read_provider_table(Path(env["MC_PROVIDER_TABLE_DIR"])),
        fixture.recorder,
        fixture.custody,
        {},
    )
    state = SessionState(
        unit=spec.unit,
        session=session,
        provider=spec.pin.provider,
        pin=spec.pin.version,
        configuration_hash=spec.configuration_hash,
        instruction_hash=spec.instruction_hash,
        tools_hash=spec.tools_hash,
        composition_hash=spec.composition_hash,
        session_ref=spec.ref.handle["thread_id"],
        delivery=ctx.delivery,
        wait_id=None,
        release_id=None,
        owed=tuple(ctx.outputs.owed()),
        stop=False,
    )
    failures = []
    gate = AsyncMock(return_value=UnitGate(True, "active", "running", True, False))
    provider_drive = fixture.adapter.drive

    async def observe(session_ref, prepared, drive_ctx):
        attempt = activity.info().attempt
        assert drive_ctx.driver == (1, attempt)
        previous = len(requests)
        try:
            return await provider_drive(session_ref, prepared, drive_ctx)
        except ServiceUnavailable as exc:
            failures.append((attempt, len(requests) - previous, exc.reason))
            if attempt == 2:
                # Let the third execution exit at the unit gate after two real failures.
                gate.return_value = UnitGate(True, "ended", "cancelled", True, True)
            raise

    client = await Client.connect(
        env["MC_TEMPORAL_ADDRESS"], namespace=env["MC_TEMPORAL_NAMESPACE"]
    )
    queue = "conformance-provider-retry-" + uuid4().hex
    with (
        patch.object(units, "read_gate", gate),
        patch.object(sessions, "configuration", AsyncMock(return_value=cfg)),
        patch.object(
            sessions, "materialize", AsyncMock(return_value=(fixture.adapter, spec, None))
        ),
        patch.object(fixture.adapter, "drive", observe),
    ):
        async with Worker(
            client,
            task_queue=queue,
            activities=[SessionActivityRegistrations(sessions).drive_session],
            workflows=[RetryWalk],
        ):
            handle = await client.start_workflow(
                RetryWalk.run,
                state,
                id=queue,
                task_queue=queue,
                execution_timeout=timedelta(seconds=75),
            )
            outcome = await handle.result()
            history = await handle.fetch_history()
    assert outcome.kind == "ended" and outcome.state.stop
    started = [
        e.activity_task_started_event_attributes
        for e in history.events
        if e.HasField("activity_task_started_event_attributes")
    ]
    assert [e.attempt for e in started] == [3]
    print(
        "Persistent provider error",
        queue,
        "session",
        session,
        "failures",
        failures,
        "completed attempt",
        started[0].attempt,
    )
    assert failures == [(1, 3, "provider:deep_agents"), (2, 3, "provider:deep_agents")]
    rows = await fixture.entries(session)
    assert sorted(r.facts["try"] for r in rows if r.kind == "provider_status") == [1, 2, 3]
    assert not any(r.kind == "fault" and r.facts["kind"] == "declined" for r in rows)
    return {
        "failed_attempts": [list(item) for item in failures],
        "completed_attempt": started[0].attempt,
    }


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
    return {"end": result.end, "fault": fault.facts["kind"], "state": fault.state}


async def verify_historical_ending(fixture, session):
    spec, ctx = await prepare(
        fixture, session, {"text": "first"}, True, {"text": "partial repair", "fault": "cut_short"}
    )
    first = await fixture.adapter.drive(spec.ref, spec, ctx)
    assert first.end == "complete"
    ctx.repair, ctx.repair_number, ctx.driver = ("submission",), 1, (2, 1)
    repair = await fixture.adapter.drive(spec.ref, spec, ctx)
    assert repair.end == "cut_short" and repair.point != first.point
    ctx.repair = ()
    observed = []
    with patch.object(spec.native, "astream", side_effect=AssertionError("model run again")):
        for driver, expected in enumerate((first, repair), 3):
            selected = await fixture.adapter.resume_at(spec, expected.point, fork=False)
            ctx.driver = (driver, 1)
            actual = await fixture.adapter.drive(selected, spec, ctx)
            assert actual == expected
            observed.append(actual.end)
    return {"selected_endings": observed}


async def verify_drive_kinds(fixture, *, record=False):
    base = 100000 + uuid4().int % 1000000000
    requests = []
    original = ScriptedChatModel._chunks

    def observe(model, messages):
        requests.append(tuple((type(m).__name__, repr(m.content)) for m in messages))
        yield from original(model, messages)

    cases = {}
    outcomes = {}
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
            name = f"{end}_{'owed' if owes else 'no_outputs'}_{reply.get('fault', 'normal')}"
            cases[name] = {"reply": reply, "outputs_owed": owes}
            outcomes[name] = {"kind": result.kind, "end": result.end}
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
            outcomes[name]["model_requests"] = len(requests) - before
            outcomes[name]["settlement"] = settlement(ctx.outputs.owed(), result.end)
        outcomes["persistent_provider_error"] = await persistent_error(fixture, base + 5, requests)
        outcomes["terminal_cut_short"] = await verify_terminal_cut_short(fixture, base + 6)
        outcomes["historical_ending"] = await verify_historical_ending(fixture, base + 7)
    cases["persistent_provider_error"] = {"fault": "provider_error", "times": 999}
    cases["terminal_cut_short"] = {"fault": "cut_short", "lose_before_fault_record": True}
    cases["historical_ending"] = {"first": "complete", "repair": "cut_short", "select": [1, 2]}
    receipt = verify_report(
        SUITES / "adapter",
        "The drive kinds",
        cases,
        version("deepagents"),
        EVIDENCE / "adapter/drive_kinds.json",
        record=record,
        observations=outcomes,
    )
    write_document(ROOT / ".generated/conformance/deep_agents/adapter/drive_kinds.json", receipt)
