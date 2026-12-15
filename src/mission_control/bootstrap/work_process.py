"""Serve the health endpoint and the installation's versioned agent queue."""

from __future__ import annotations

import asyncio
import logging
import os
import socket
import sys
import tomllib
from datetime import UTC, datetime
from functools import partial
from importlib.resources import files
from pathlib import Path
from typing import cast

import certifi

from mission_control.adapters.compute_runner import run_bounded
from mission_control.adapters.knowledge.candidate_dispatcher import CandidateDispatcher
from mission_control.adapters.local.export_publication import ExportPublisher
from mission_control.adapters.local.export_routes import ExportRoutes
from mission_control.adapters.local.idempotent_effects import IdempotentEffects
from mission_control.adapters.local.workspace_notebook import configured as configured_notebook
from mission_control.adapters.mcp.mcp_server_client import McpServerClient
from mission_control.adapters.postgres.postgres_child_broker import PostgresChildBroker
from mission_control.adapters.postgres.postgres_compute_cache import PostgresComputeCache
from mission_control.adapters.postgres.postgres_covered_calls import PostgresCoveredCalls
from mission_control.adapters.postgres.postgres_run_ledger import PostgresRunLedger
from mission_control.adapters.postgres.postgres_sandbox_rows import PostgresSandboxRows
from mission_control.adapters.postgres.postgres_secret_store import PostgresSecretStore
from mission_control.adapters.postgres.postgres_session_recorder import PostgresSessionRecorder
from mission_control.adapters.postgres.scope import AsyncpgLoginPool, Scope
from mission_control.adapters.postgres.wrappers import functions
from mission_control.adapters.sandbox.daytona_sandbox import SECRET as DAYTONA_SECRET
from mission_control.adapters.sandbox.daytona_sandbox import DaytonaSandbox
from mission_control.adapters.sandbox.docker_cli import DockerCli
from mission_control.adapters.sandbox.docker_sandbox import DEFAULT_SUBNETS, DockerSandbox
from mission_control.adapters.sandbox.langsmith_sandbox import (
    DEFAULT_ENDPOINT as LANGSMITH_ENDPOINT,
)
from mission_control.adapters.sandbox.langsmith_sandbox import SECRET as LANGSMITH_SECRET
from mission_control.adapters.sandbox.langsmith_sandbox import LangSmithSandbox
from mission_control.adapters.sandbox.langsmith_sandbox import ResolveKey as LangSmithResolveKey
from mission_control.adapters.sandbox.sandbox_provisioner import SandboxProvisioner
from mission_control.adapters.secret_store.value_cipher import ValueCipher
from mission_control.adapters.temporal.run_starter import TemporalRunStarter
from mission_control.adapters.temporal.runtime.activities.call_activity import CallActivities
from mission_control.adapters.temporal.runtime.activities.child_exchange_activity import (
    ChildActivity,
)
from mission_control.adapters.temporal.runtime.activities.compute_registration import (
    ComputeRegistration,
)
from mission_control.adapters.temporal.runtime.activities.drive_session_activity import (
    SessionActivityRegistrations,
)
from mission_control.adapters.temporal.runtime.activities.unit_activities import UnitActivities
from mission_control.adapters.temporal.runtime.capacity_reporter import (
    CapacityReporter,
    RunningActivities,
)
from mission_control.adapters.temporal.runtime.worker_composition import (
    build_compute_worker,
    build_work_worker,
    serve_worker,
)
from mission_control.adapters.temporal.runtime.workflows.agent_unit import AgentUnitWorkflow
from mission_control.adapters.temporal.runtime.workflows.child_exchange_workflow import (
    ChildExchangeWorkflow,
)
from mission_control.adapters.temporal.temporal_client import TemporalClient
from mission_control.application.edge.show_status import PROBE_SECONDS
from mission_control.application.edge.startup import NamedCheck
from mission_control.application.engine.compute_activity import ComputeActivity
from mission_control.application.engine.covered_launch import CoveredLaunch
from mission_control.application.engine.loop_results import loop_outputs
from mission_control.application.engine.map_results import map_outputs, subgraph_outputs
from mission_control.application.engine.session_activities import SessionActivities
from mission_control.application.engine.unit_services import UnitServices
from mission_control.application.people.secrets_module import SecretsModule
from mission_control.application.ports.blob_custody_port import BlobScope
from mission_control.application.ports.faults import ServiceUnavailable
from mission_control.application.ports.provider_port import ProviderRefused
from mission_control.application.ports.sandbox_provisioner_port import ExitAccess
from mission_control.application.record.session_recorder import SessionRecorder
from mission_control.bootstrap.knowledge import knowledge_stage
from mission_control.bootstrap.process_settings import BINDS, ProcessSettings
from mission_control.bootstrap.provider_settings import configured_table, scripted_model_refusal
from mission_control.bootstrap.serving import (
    build_object_storage,
    installation_provider,
    make_startup_checks,
    run_entry_point,
    run_process,
)
from mission_control.domain.engine.compiler import release_registries
from mission_control.domain.engine.unit_wire import UnitRef
from mission_control.domain.json_value import JsonValue
from mission_control.domain.record.redaction import load_redaction_patterns
from mission_control.domain.surface.edge_types import ProcessName, Refusal, TenantId
from mission_control.domain.surface.operation_spec import LAUNCH_START_NAME
from mission_control.interfaces.http.health import Health, make_app
from mission_control.release import RELEASE

PROCESS: ProcessName = "work"


def exit_access_of(settings: ProcessSettings) -> ExitAccess | None:
    """10, 7.7 and 7.8 rule 4: how a networked sandbox reaches the exit. The bundle is the public
    authorities, the exit's authority's certificate, and outside production the fixture authority's
    (rule 8); never a key. None without `MC_EXIT_AUTHORITY_CERT_FILE`: no networked start."""
    cert_file = settings.values.get("MC_EXIT_AUTHORITY_CERT_FILE")
    if not cert_file:
        return None
    authority = Path(cert_file).read_bytes()
    bundle = Path(certifi.where()).read_bytes().rstrip() + b"\n" + authority
    fixture = settings.values.get("MC_EXIT_FIXTURE_AUTHORITY_FILE")
    if fixture and not settings.production:
        bundle = bundle.rstrip() + b"\n" + Path(fixture).read_bytes()
    return ExitAccess(
        proxy_url=settings.values.get("MC_SANDBOX_EXIT_URL") or "http://mc-exit:8080",
        container=settings.values.get("MC_SANDBOX_EXIT_CONTAINER") or "mc-exit",
        bundle_pem=bundle,
        authority_pem=authority,
    )


def provider_key(
    pool: AsyncpgLoginPool, secrets_module: SecretsModule, name: str
) -> LangSmithResolveKey:
    """7.5 rule 3: a hosted sandbox provider's key (`langsmith_api_key`, `daytona_api_key`),
    resolved from the tenant's store at each call to that provider on `mc_unit`, for its client
    alone; never read from the process environment."""

    async def resolve(tenant: TenantId) -> str:
        application = str(await functions.tenant_application(pool, tenant))
        found = await secrets_module.resolve(BlobScope(tenant, application), [name])
        return found[name]

    return resolve


def langsmith_key(pool: AsyncpgLoginPool, secrets_module: SecretsModule) -> LangSmithResolveKey:
    return provider_key(pool, secrets_module, LANGSMITH_SECRET)


def sandbox_provisioner(
    settings: ProcessSettings,
    pool: AsyncpgLoginPool,
    custody: object,
    secrets_module: SecretsModule | None = None,
) -> SandboxProvisioner:
    """10, 7.6 to 7.9: the provisioner with Mission Control's own sandbox provider, networked
    through the exit, and the hosted ones (Daytona, opt-in, and LangSmith)
    where the installation holds a secrets key."""
    key = installation_provider(settings)
    docker = DockerSandbox(
        DockerCli(os.environ, settings.values.get("MC_SANDBOX_DOCKER_HOST")),
        settings.values.get("MC_SANDBOX_SUBNETS") or DEFAULT_SUBNETS,
    )
    providers: dict[str, object] = {"docker": docker}
    if secrets_module is not None:
        resolve = langsmith_key(pool, secrets_module)
        endpoint = settings.values.get("MC_LANGSMITH_ENDPOINT") or LANGSMITH_ENDPOINT
        providers["langsmith"] = LangSmithSandbox(resolve, endpoint)
        providers["daytona"] = DaytonaSandbox(provider_key(pool, secrets_module, DAYTONA_SECRET))
    if key not in providers:
        raise ValueError(f"MC_SANDBOX_PROVIDER: `{key}` needs the installation's secrets key")
    return SandboxProvisioner(
        providers,  # type: ignore[arg-type]
        PostgresSandboxRows(pool),
        custody,  # type: ignore[arg-type]
        exit_access_of(settings),
    )


async def serve(settings: ProcessSettings) -> int:
    from mission_control.adapters.providers.deep_agents.adapter import DeepAgentsAdapter
    from mission_control.adapters.providers.deep_agents.checkpoint_store import CheckpointStore
    from mission_control.adapters.providers.deep_agents.child_exchange import drive_exchange
    from mission_control.adapters.providers.deep_agents.model_factory import (
        ModelSettings,
        configure,
        scripted_model_check,
    )

    # No key is read from this process's environment: a model's key and each MCP header's secret
    # are the tenant's, resolved from the store once in each session activity (10, 7.10; R-10-83).
    configure(
        ModelSettings(hold_dir=settings.values.get("MC_HOLD_DIR"), proxy=settings.provider_proxy)
    )

    registries = release_registries()
    table = configured_table(PROCESS, settings, registries)
    pool = AsyncpgLoginPool("mc_unit", settings.login_url("mc_unit"))
    temporal = TemporalClient(
        settings.text("MC_TEMPORAL_ADDRESS"), settings.text("MC_TEMPORAL_NAMESPACE"), PROBE_SECONDS
    )
    custody, check, close_storage = build_object_storage(PROCESS, settings, pool)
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
    secrets = SecretsModule(
        PostgresSecretStore(pool), ValueCipher(settings.path("MC_SECRETS_KEY_FILE"))
    )
    sandboxes = sandbox_provisioner(settings, pool, custody, secrets)
    remote = McpServerClient(settings.production, proxy=settings.provider_proxy)
    binding = settings.values.get("MC_KNOWLEDGE_BINDING_FILE")
    candidates = CandidateDispatcher(Path(binding), pool, custody) if binding else None
    adapter = DeepAgentsAdapter(
        custody,
        CheckpointStore(pool, custody),
        settings.production,
        remote,
        registration=candidates.registration if candidates else None,
        notebook=configured_notebook(settings.values.get("MC_NOTEBOOK_BINDING_FILE")),
        sandboxes=sandboxes,
        secrets=secrets,
    )
    pins = tomllib.loads(
        (files("mission_control.adapters.providers.deep_agents") / "pins.toml").read_text()
    )["pins"]
    ledger = PostgresRunLedger(pool)
    units = UnitServices(ledger, recorder)
    unit_acts = UnitActivities(units)
    slots = int(settings.text("MC_AGENT_SLOTS"))
    running = RunningActivities(slots)
    children = ChildActivity(
        settings.installation,
        PostgresChildBroker(pool),
        temporal,
        custody,
        recorder,
        partial(drive_exchange, adapter),
        units,
        running,
    )

    async def memory_pin(unit: UnitRef, session: int) -> dict[str, JsonValue] | None:
        return cast(
            dict[str, JsonValue] | None,
            await functions.pin_session_memory(
                pool,
                Scope(TenantId(unit.tenant), unit.application),
                unit.run_id,
                unit.address,
                unit.attempt,
                session,
            ),
        )

    sessions = SessionActivityRegistrations(
        SessionActivities(
            {adapter.pin.provider: adapter},
            units,
            table,
            recorder,
            custody,
            pins,
            remote,
            children.service,
            memory_pin,
            sandboxes,
            secrets,
        )
    )
    reporter = CapacityReporter(ledger, f"{socket.gethostname()}:{os.getpid()}", slots, running)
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
            [AgentUnitWorkflow, ChildExchangeWorkflow],
            [
                *sessions.activities(),
                children.execute,
                unit_acts.settle_attempt,
                unit_acts.claim_hint,
            ],
            slots,
            running,
        )
        # A parked parent still occupies a Temporal activity task. Poll children independently
        # so a queue full of parents can hand their shared execution permits to their children.
        child_worker = build_work_worker(
            client,
            settings.installation,
            RELEASE,
            [ChildExchangeWorkflow],
            [children.execute],
            slots,
            running,
            queue_class="agent-child",
        )
        compute = ComputeRegistration(
            ComputeActivity(
                units,
                recorder,
                PostgresComputeCache(pool),
                run_bounded,
                {"map": map_outputs, "loop": loop_outputs, "subgraph": subgraph_outputs},
                IdempotentEffects(pool, settings.values.get("MC_EFFECT_TARGETS_FILE")).deliver,
                knowledge_stage(settings, custody),
            )
        )
        calls = CallActivities(
            CoveredLaunch(
                PostgresCoveredCalls(pool, start_operation=LAUNCH_START_NAME),
                ledger,
                custody,
            ),
            TemporalRunStarter(temporal.wait_connected, settings.installation),
            pool,
            recorder,
        )
        compute_worker = build_compute_worker(
            client,
            settings.installation,
            RELEASE,
            [
                compute.run,
                compute.cancel_knowledge,
                calls.start,
                calls.reconcile,
                calls.cancel,
                calls.ended,
                unit_acts.settle_attempt,
                unit_acts.claim_hint,
                unit_acts.wait_closed,
            ],
        )
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(serve_worker(child_worker, client, settings.installation, RELEASE))
            tasks.create_task(serve_worker(compute_worker, client, settings.installation, RELEASE))
            if candidates:
                tasks.create_task(candidates.run())
            if publication := settings.values.get("MC_EXPORT_BINDINGS_FILE"):
                tasks.create_task(
                    ExportPublisher(ExportRoutes.load(publication), pool, custody).run()
                )
            tasks.create_task(reporter.run_forever())
            tasks.create_task(serve_worker(worker, client, settings.installation, RELEASE))

    async def verify_sandboxes() -> Refusal | None:
        # 10, 7.7: the Docker Engine answers, or the work process does not start; then one sweep
        # of the installation's orphaned sandboxes (A4).
        docker = cast(DockerSandbox, sandboxes.providers["docker"])
        ran = await docker.cli.run(["version", "-f", "{{.Server.Version}}"])
        if ran.code != 0:
            raise ServiceUnavailable("sandbox:docker")
        await sandboxes.sweep_engine()
        return None

    try:
        startup = make_startup_checks(
            PROCESS,
            (pool,),
            (
                check,
                NamedCheck("scripted_model", verify_scripted),
                NamedCheck("sandbox_host", verify_sandboxes),
            ),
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
    return run_entry_point(PROCESS, serve)


if __name__ == "__main__":
    sys.exit(main())
