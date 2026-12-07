"""Serve the health endpoint and the installation's versioned agent queue."""

from __future__ import annotations

import asyncio
import logging
import os
import socket
import sys
import tomllib
from datetime import UTC, datetime
from importlib.resources import files
from pathlib import Path

from mission_control.adapters.mcp.mcp_server_client import McpServerClient
from mission_control.adapters.postgres.postgres_run_ledger import PostgresRunLedger
from mission_control.adapters.postgres.postgres_session_recorder import PostgresSessionRecorder
from mission_control.adapters.postgres.scope import AsyncpgLoginPool
from mission_control.adapters.temporal.runtime.activities.drive_session_activity import (
    SessionActivityRegistrations,
)
from mission_control.adapters.temporal.runtime.activities.unit_activities import UnitActivities
from mission_control.adapters.temporal.runtime.capacity_reporter import (
    CapacityReporter,
    RunningActivities,
)
from mission_control.adapters.temporal.runtime.worker_composition import (
    build_work_worker,
    serve_worker,
)
from mission_control.adapters.temporal.runtime.workflows.agent_unit import AgentUnitWorkflow
from mission_control.adapters.temporal.temporal_client import TemporalClient
from mission_control.application.edge.show_status import PROBE_SECONDS
from mission_control.application.edge.startup import NamedCheck
from mission_control.application.engine.session_activities import SessionActivities
from mission_control.application.engine.unit_services import UnitServices
from mission_control.application.ports.provider_port import ProviderRefused
from mission_control.application.record.session_recorder import SessionRecorder
from mission_control.bootstrap.process_settings import BINDS, ProcessSettings
from mission_control.bootstrap.provider_settings import configured_table, scripted_model_refusal
from mission_control.bootstrap.serving import object_storage_of, run_process, start, startup_of
from mission_control.domain.engine.compiler import release_registries
from mission_control.domain.record.redaction import load_redaction_patterns
from mission_control.domain.surface.edge_types import ProcessName, Refusal
from mission_control.interfaces.http.health import Health, make_app
from mission_control.release import RELEASE

PROCESS: ProcessName = "work"


async def serve(settings: ProcessSettings) -> int:
    from mission_control.adapters.providers.deep_agents.adapter import DeepAgentsAdapter
    from mission_control.adapters.providers.deep_agents.checkpoint_store import CheckpointStore
    from mission_control.adapters.providers.deep_agents.model_factory import (
        ModelSettings,
        configure,
        scripted_model_check,
    )

    configure(
        ModelSettings(
            anthropic_api_key=os.environ.get("ANTHROPIC_API_KEY"),
            openai_api_key=os.environ.get("OPENAI_API_KEY"),
            hold_dir=settings.values.get("MC_HOLD_DIR"),
        )
    )

    registries = release_registries()
    table = configured_table(PROCESS, settings, registries)
    pool = AsyncpgLoginPool("mc_unit", settings.login_url("mc_unit"))
    temporal = TemporalClient(
        settings.text("MC_TEMPORAL_ADDRESS"), settings.text("MC_TEMPORAL_NAMESPACE"), PROBE_SECONDS
    )
    custody, check, close_storage = object_storage_of(PROCESS, settings, pool)
    patterns = load_redaction_patterns(
        Path(str(files("mission_control.domain.record") / "redaction_patterns.toml"))
    )
    recorder = SessionRecorder(
        PostgresSessionRecorder(pool),
        custody,
        patterns,
        lambda: datetime.now(UTC),
        logging.getLogger("mission_control.record"),
        registries,
    )
    remote = McpServerClient(production=settings.production)
    adapter = DeepAgentsAdapter(
        custody, CheckpointStore(pool, custody), settings.production, remote
    )
    pins = tomllib.loads(
        (files("mission_control.adapters.providers.deep_agents") / "pins.toml").read_text()
    )["pins"]
    ledger = PostgresRunLedger(pool)
    units = UnitServices(ledger, recorder)
    unit_acts = UnitActivities(units)
    sessions = SessionActivityRegistrations(
        SessionActivities(
            {adapter.pin.provider: adapter}, units, table, recorder, custody, pins, remote
        )
    )
    slots = int(settings.text("MC_AGENT_SLOTS"))
    running = RunningActivities()
    reporter = CapacityReporter(
        ledger, f"{socket.gethostname()}:{os.getpid()}", slots, running.count_running
    )
    health = Health()

    async def verify_scripted() -> Refusal | None:
        try:
            scripted_model_check(settings.production)
        except ProviderRefused as error:
            if error.code != "SCRIPTED_MODEL_REFUSED":
                raise
            return scripted_model_refusal(PROCESS, registries)
        return None

    async def connect() -> None:
        client = await temporal.wait_connected()
        worker = build_work_worker(
            client,
            settings.installation,
            RELEASE,
            [AgentUnitWorkflow],
            [*sessions.activities(), unit_acts.settle_attempt, unit_acts.claim_hint],
            slots,
            running,
        )
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(reporter.run_forever())
            tasks.create_task(serve_worker(worker, client, settings.installation, RELEASE))

    try:
        startup = startup_of(
            PROCESS, (pool,), (check, NamedCheck("scripted_model", verify_scripted))
        )
        return await run_process(
            PROCESS, make_app(health), settings.text(BINDS[PROCESS]), health, startup, connect
        )
    finally:
        try:
            await adapter.aclose()
        finally:
            try:
                await pool.close()
            finally:
                await close_storage()


def main() -> int:
    return start(PROCESS, serve)


if __name__ == "__main__":
    sys.exit(main())
