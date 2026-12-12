"""Exercise session integrity refusals before dispatch on separately admitted real units."""

import asyncio
import tomllib
from dataclasses import replace
from datetime import UTC, datetime
from importlib.resources import files
from pathlib import Path
from uuid import UUID, uuid4

import pytest
import yaml
from temporalio.client import Client
from tests.acceptance.engine_recovery_walks import attempt_row
from tests.acceptance.launch_walk import LaunchWalk
from tests.conformance.deep_agents.record_fixture import RealProvider

from mission_control.adapters.postgres.postgres_run_ledger import PostgresRunLedger
from mission_control.adapters.postgres.postgres_session_recorder import PostgresSessionRecorder
from mission_control.adapters.postgres.scope import AsyncpgLoginPool, Scope
from mission_control.adapters.postgres.wrappers import functions
from mission_control.adapters.temporal.runtime.workflows.agent_unit import AgentUnitWorkflow
from mission_control.application.engine.session_activities import SessionActivities
from mission_control.application.engine.tick import Tick
from mission_control.application.engine.unit_services import UnitServices
from mission_control.application.ports.provider_port import ProviderRefused
from mission_control.application.workflow.provider_source import read_provider_table
from mission_control.domain.engine.canonical_json import hash_bytes
from mission_control.domain.engine.expressions import CelExpressionEvaluator
from mission_control.domain.engine.scheduler.scheduler import Scheduler
from mission_control.domain.engine.scheduler.state import RunId
from mission_control.domain.engine.session_wire import SessionClose, UnitCarry
from mission_control.domain.engine.temporal_names import derive_unit_workflow_id, name_task_queue
from mission_control.domain.engine.unit_wire import (
    ClaimHintInput,
    RunInput,
    SettleInput,
    TickInput,
    UnitStart,
)
from mission_control.domain.launch.launch_ids import decision_id_for
from mission_control.domain.surface.edge_types import TenantId


def _approve(walk: LaunchWalk) -> UUID:
    sealed = walk.submit()
    approved = walk.reply(walk.request("launch_approve", walk.decision(sealed), owner=True))
    assert approved["state"] == "approved"
    return UUID(sealed["run_id"])


async def _admit(walk, fixture, api, tick) -> UnitStart:
    # Stop at the real worker dispatch boundary so the conformance input can be changed.
    run = RunId(await asyncio.to_thread(_approve, walk))
    env = walk.env
    installed = yaml.safe_load(
        await asyncio.to_thread(Path(env["MC_INSTALLATION_FILE"]).read_bytes)
    )
    person = UUID(installed["owner"]["principal"])
    scope = Scope(TenantId(fixture.unit.tenant), fixture.unit.application)
    await functions.start_run(
        api,
        scope,
        run,
        decision_id_for(scope.tenant, run),
        "launch_start",
        uuid4(),
        person,
        [{"kind": "person", "principal": str(person)}],
        {"grant": "owner"},
        str(uuid4()),
    )
    work = await tick.run(
        TickInput(RunInput(run, scope.tenant, scope.application, ""), uuid4(), ("start",))
    )
    (start,) = work.start
    assert start.unit.address == "scan"
    return start


async def verify_session_refusals(walk: LaunchWalk, fixture: RealProvider) -> None:
    env = walk.env
    api = AsyncpgLoginPool("mc_api", env["MC_DATABASE_URL_API"])
    decider = AsyncpgLoginPool("mc_decider", env["MC_DATABASE_URL_DECIDER"])
    units = UnitServices(PostgresRunLedger(fixture.pool), fixture.recorder)
    table = read_provider_table(Path(env["MC_PROVIDER_TABLE_DIR"]))
    adapter = fixture.adapter
    package = files("mission_control.adapters.providers.deep_agents")
    pins = tomllib.loads((package / "pins.toml").read_text())["pins"]
    providers = {adapter.pin.provider: adapter}
    sessions = SessionActivities(providers, units, table, fixture.recorder, fixture.custody, pins)
    tick = Tick(
        PostgresRunLedger(decider),
        Scheduler(CelExpressionEvaluator()),
        env["MC_INSTALLATION"],
        lambda: datetime.now(UTC),
    )
    client = await Client.connect(
        env["MC_TEMPORAL_ADDRESS"], namespace=env["MC_TEMPORAL_NAMESPACE"]
    )
    try:
        for reason in ("configuration", "composition", "session", "pin"):
            start = await _admit(walk, fixture, api, tick)
            wrong = hash_bytes(f"absent {reason} {uuid4()}".encode())
            carry = None
            if reason == "configuration":
                start = replace(start, configuration_hash=wrong)
            elif reason == "composition":
                start = replace(start, plan_hash=wrong)
            elif reason == "session":
                state = await sessions.prepare_session(start)
                state = await sessions.deliver_plan(state)
                carry = UnitCarry(replace(state, tools_hash=wrong), 0, 0)
            if reason == "pin":
                row = table.row(adapter.pin.provider)
                assert row is not None
                changed = replace(
                    table, _rows={**table._rows, row.provider: replace(row, pin="0.0.0")}
                )
                mismatched = SessionActivities(
                    providers, units, changed, fixture.recorder, fixture.custody, pins
                )
                with pytest.raises(ProviderRefused) as caught:
                    await mismatched.prepare_session(start)
                assert caught.value.code == "PROVIDER_PIN_MISMATCH"
                from mission_control.domain.engine.session_wire import opening_state

                state = opening_state(start)
                await sessions.end_session(SessionClose(state, "refused"))
                await units.settle_attempt(SettleInput(start.unit, "refused"))
                await sessions.teardown(state)
                await units.claim_hint(ClaimHintInput(start.unit, start.scope_workflow_id))
            else:
                handle = await client.start_workflow(
                    AgentUnitWorkflow.run,
                    args=[start, carry],
                    id=derive_unit_workflow_id(
                        start.scope_workflow_id, start.unit.address, start.unit.attempt
                    ),
                    task_queue=name_task_queue(env["MC_INSTALLATION"], "agent"),
                )
                await asyncio.wait_for(handle.result(), 90)
                history = await handle.fetch_history()
                closing = [
                    e.activity_task_scheduled_event_attributes.activity_type.name
                    for e in history.events
                    if e.HasField("activity_task_scheduled_event_attributes")
                ]
                assert closing[-4:] == [
                    "end_session",
                    "unit.settle_attempt",
                    "teardown",
                    "unit.claim_hint",
                ]
            rows = await PostgresSessionRecorder(api).session_entries(
                fixture.scope, RunId(start.unit.run_id), "scan/attempt:1/session:1", None, 100
            )
            (fault,) = [row for row in rows if row.kind == "fault"]
            code = "PROVIDER_PIN_MISMATCH" if reason == "pin" else "CONFIGURATION_CHANGED"
            assert fault.facts["code"] == code
            if reason != "pin":
                assert fault.facts["reason"] == reason
            assert rows[-1].kind == "session_ended" and rows[-1].facts["settlement"] == "refused"
            (attempt,) = await asyncio.to_thread(attempt_row, walk, start.unit.run_id, "scan")
            assert attempt[:2] == (start.unit.attempt, "refused")
    finally:
        await api.close()
        await decider.close()
