"""The local API process (01 section 7.8).

The operation registry supplies the HTTP, MCP and CLI contracts. The API verifies the caller
against PostgreSQL, wires the compiler and launch gate to blob custody and the contract wrappers,
and starts a committed run through Temporal. A successful startup binds the database contract
version used when sealing a run configuration.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path

from mission_control.adapters.local.ceremony_signer import CeremonySigner, PageCredentialKeys
from mission_control.adapters.local.local_issuer_keys import LocalIssuerKeys, read_issuer_key
from mission_control.adapters.local.workspace_notebook import configured as configured_notebook
from mission_control.adapters.mcp.mcp_server_client import McpServerClient
from mission_control.adapters.passkeys.passkey_verifier import PasskeyVerifier
from mission_control.adapters.postgres.postgres_catalog import PostgresCatalog
from mission_control.adapters.postgres.postgres_check_results import PostgresCheckResults
from mission_control.adapters.postgres.postgres_launch_gate import PostgresLaunchGate
from mission_control.adapters.postgres.postgres_people import PostgresPeople
from mission_control.adapters.postgres.postgres_principal_reads import PostgresPrincipalReads
from mission_control.adapters.postgres.postgres_run_ledger import PostgresRunLedger
from mission_control.adapters.postgres.postgres_secret_store import PostgresSecretStore
from mission_control.adapters.postgres.postgres_session_recorder import PostgresSessionRecorder
from mission_control.adapters.postgres.scope import AsyncpgLoginPool
from mission_control.adapters.postgres.wrappers import functions
from mission_control.adapters.secret_store.value_cipher import ValueCipher
from mission_control.adapters.temporal.run_starter import TemporalRunStarter
from mission_control.adapters.temporal.temporal_client import TemporalClient
from mission_control.application.authoring.authoring_operations import (
    compiler_code_facts,
    make_authoring_operations,
)
from mission_control.application.authoring.draft_check import DraftCheck, NoWindowComposer
from mission_control.application.authoring.fit import fit_entry
from mission_control.application.authoring.hook_routes import HookRoutes
from mission_control.application.authoring.operation_refusal import operation_refusal
from mission_control.application.authoring.provider_source import check_provider_runnable
from mission_control.application.authoring.world_reader import WorldReader
from mission_control.application.catalog.catalog import SHIPPED_SEED_DIR, Catalog, ShippedInvalid
from mission_control.application.catalog.catalog_operations import catalog_operations
from mission_control.application.edge.edge_codes import edge_refusal, log_event
from mission_control.application.edge.operation_dispatcher import OperationDispatcher
from mission_control.application.edge.request_parse import mint_request_id
from mission_control.application.edge.request_verifier import RequestVerifier
from mission_control.application.edge.scoped_principal_grants import ScopedPrincipalGrants
from mission_control.application.edge.show_status import (
    PROBE_SECONDS,
    StatusSources,
    make_show_status,
    show_status_entry,
)
from mission_control.application.edge.startup import STARTUP_LOG, NamedCheck, snapshot_refusal
from mission_control.application.engine.fork_groups import group_operations
from mission_control.application.engine.fork_plans import ForkPlans
from mission_control.application.engine.output_edits import OutputEdits, edit_operation
from mission_control.application.engine.review_inputs import review_inputs
from mission_control.application.engine.run_reads import make_run_reads
from mission_control.application.engine.steering import CommandDesk, command_entries
from mission_control.application.engine.task_rounds import packet_operation, review_operation
from mission_control.application.launch.launch_gate import LaunchGate
from mission_control.application.launch.launch_operations import make_launch_operations
from mission_control.application.people.page_acts import person_operations
from mission_control.application.people.sandbox_world import SandboxWorld
from mission_control.application.people.secret_operations import secret_operations
from mission_control.application.people.secrets_module import SecretsModule
from mission_control.application.people.takeover import TakeoverDesk, takeover_entries
from mission_control.application.record.entry_reads import entry_read_entries
from mission_control.application.record.record_stream import record_operations
from mission_control.application.record.session_recorder import SessionRecorder
from mission_control.bootstrap.install import read_seed
from mission_control.bootstrap.process_settings import BINDS, ProcessSettings
from mission_control.bootstrap.provider_settings import (
    configured_table,
    provider_start_refusal,
    scripted_model_refusal,
)
from mission_control.bootstrap.serving import (
    RefusedToStart,
    installation_provider,
    object_storage_of,
    run_process,
    start,
    startup_of,
    unreadable,
)
from mission_control.domain.engine.compiler import Compiler, CompilerRegistries, release_registries
from mission_control.domain.engine.compiler.yaml_document import ParsedDocument, read_document
from mission_control.domain.engine.expressions.expression_evaluator import CelExpressionEvaluator
from mission_control.domain.engine.scheduler.scheduler import CURRENT_SCHEDULER
from mission_control.domain.launch.launch_types import LaunchSettings
from mission_control.domain.record.redaction import load_redaction_patterns
from mission_control.domain.search.provider_table import ProviderTableError, ProviderTableReader
from mission_control.domain.surface.edge_types import (
    OperationEntry,
    ProcessName,
    Refusal,
    RegistrySnapshot,
)
from mission_control.domain.surface.operation_registry import (
    OperationRegistry,
    RegistryError,
    snapshot_from_json,
)
from mission_control.interfaces.http.api_binder import ApiBinder
from mission_control.interfaces.http.health import Health, make_app
from mission_control.interfaces.http.pages.notebook_pages import NotebookPages
from mission_control.interfaces.http.pages.people_pages import PeoplePages
from mission_control.interfaces.mcp.mcp_binder import McpBinder
from mission_control.interfaces.socketio.socketio_binder import SocketIoBinder
from mission_control.release import RELEASE

PROCESS: ProcessName = "api"


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(UTC)


def load_shipped() -> RegistrySnapshot | None:
    """The snapshot a cut release ships, `mission_control/shipped/registry.json`, its hash
    computed again by `snapshot_from_json`; None at the release `dev`, where nothing is shipped
    (A2). A file whose hash is not its own (12.4, 9.5 step 2), or one that is missing or does not
    parse, refuses the start `INTERNAL_ERROR`: the cause in the log under the request id the
    refusal is printed with, none of it in the refusal."""
    if RELEASE == "dev":
        return None
    shipped = resources.files("mission_control") / "shipped" / "registry.json"
    try:
        return snapshot_from_json(json.loads(shipped.read_text(encoding="utf-8")))
    except (OSError, ValueError) as error:
        request_id = mint_request_id()
        log_event(
            "fault",
            level=logging.ERROR,
            error=error,
            logger=STARTUP_LOG,
            request_id=request_id,
            process=PROCESS,
            file=str(shipped),
            fault=type(error).__name__,
        )
        refusal = edge_refusal(
            "INTERNAL_ERROR", PROCESS, why_key="shipped_snapshot_refused", path=str(shipped)
        )
        raise RefusedToStart(refusal, request_id=request_id) from None


def has_scripted_model(directory: Path) -> bool:
    """Preserve the production scripted-model refusal ahead of the general seed refusal."""
    for path in sorted((directory / "model").glob("*.yaml")):
        try:
            document = read_document(path.read_bytes())
        except OSError:
            continue
        if isinstance(document, ParsedDocument):
            body = document.value.get("body")
            if isinstance(body, dict) and body.get("kind") == "scripted":
                return True
    return False


def compose_registry(
    sources: Callable[[], StatusSources],
    authoring: Sequence[OperationEntry],
    compiler: CompilerRegistries,
    release: str = RELEASE,
) -> tuple[OperationRegistry, RegistrySnapshot]:
    """Seal runtime and publication snapshots using identical entries and code facts."""
    registry = OperationRegistry()
    registry.register(show_status_entry(make_show_status(sources)))
    for entry in authoring:
        registry.register(entry)
    return registry, registry.snapshot(release, compiler_code_facts(compiler))


class ApiProcess:
    """The modules of the API process, built in 9.5's order."""

    def __init__(self, settings: ProcessSettings) -> None:
        self.settings = settings
        self.page_signer = None
        self.pages_origin = settings.values.get("MC_PAGES_ORIGIN")
        if self.pages_origin and "MC_PAGE_KEY_FILE" in settings.values:
            self.page_signer = CeremonySigner(
                settings.issuer, read_issuer_key(settings.path("MC_PAGE_KEY_FILE"))
            )
        self.pool = AsyncpgLoginPool("mc_api", settings.login_url("mc_api"))
        self.temporal = TemporalClient(
            settings.text("MC_TEMPORAL_ADDRESS"),
            settings.text("MC_TEMPORAL_NAMESPACE"),
            PROBE_SECONDS,
        )
        self.object_storage, self.object_storage_check, self.close_storage = object_storage_of(
            PROCESS, settings, self.pool
        )
        compiler = Compiler(release_registries(), CelExpressionEvaluator())
        installation = read_seed(settings.path("MC_INSTALLATION_FILE"), settings.installation)
        tenant, owner = installation.tenant_id, installation.owner_principal
        self.secrets = SecretsModule(
            PostgresSecretStore(self.pool), ValueCipher(settings.path("MC_SECRETS_KEY_FILE"))
        )
        table = configured_table(PROCESS, settings, compiler.registries)
        catalog = Catalog(
            PostgresCatalog(self.pool),
            McpServerClient(settings.production, self.secrets, installation.application),
            settings.production,
            owner,
            table,
        )
        development_seed = (
            settings.path("MC_SEED_DIR") if "MC_SEED_DIR" in settings.values else None
        )

        async def scripted_model() -> Refusal | None:
            if settings.production and development_seed is not None:
                if await asyncio.to_thread(has_scripted_model, development_seed):
                    return scripted_model_refusal(PROCESS, compiler.registries)
            return None

        async def catalog_seed() -> Refusal | None:
            directories = [SHIPPED_SEED_DIR]
            try:
                if development_seed is not None:
                    if settings.production:
                        raise ShippedInvalid(str(development_seed), "seed_in_production")
                    directories.append(development_seed)
                await catalog.load_shipped(tenant, directories)
            except ShippedInvalid as error:
                path, reason = str(error.path), error.reason
            except Exception:
                STARTUP_LOG.exception("Loading the catalog into PostgreSQL failed")
                path, reason = "", "database"
            else:
                return None
            refusal = operation_refusal(compiler.registries, "CATALOG_SEED_INVALID", reason, path)
            return replace(refusal, what=f"The item file {path!r} cannot be loaded: {reason}.")

        async def provider_runnable() -> Refusal | None:
            try:
                providers = await catalog.items_of_kind(tenant, owner, "provider")
                check_provider_runnable(providers, table)
            except ProviderTableError as error:
                return provider_start_refusal(compiler.registries, error).refusals[0]
            return None

        self.provider_checks = (
            NamedCheck("scripted_model", scripted_model),
            NamedCheck("catalog_seed", catalog_seed, requires_prior_success=True),
            NamedCheck("provider_runnable", provider_runnable, requires_prior_success=True),
        )
        world = WorldReader(compiler, catalog, ProviderTableReader(table))
        from mission_control.adapters.local.export_routes import ExportRoutes
        from mission_control.adapters.local.publication_lookup import PublicationLookup

        world.register_lookup(
            "transfer_contracts",
            PublicationLookup(
                ExportRoutes.load(settings.values.get("MC_EXPORT_BINDINGS_FILE")),
                installation.application,
            ),
        )
        world.register_lookup("hooks_per_provider", HookRoutes(table))
        world.register_lookup(
            "sandbox_rules",
            SandboxWorld(
                self.secrets,
                installation.application,
                [h for h in settings.values.get("MC_OWN_HOSTS", "").split(",") if h],
            ),
        )
        draft = DraftCheck(
            world,
            compiler,
            NoWindowComposer(),
            self.object_storage,
            PostgresCheckResults(self.pool),
        )
        clock = SystemClock()
        starter = TemporalRunStarter(self.temporal.connect, settings.installation)
        self.launch = LaunchGate(
            draft,
            catalog,
            self.object_storage,
            PostgresLaunchGate(self.pool, compiler.registries),
            starter,
            clock,
            LaunchSettings(
                settings.installation, settings.text("MC_API_URL"), RELEASE, "", CURRENT_SCHEDULER
            ),
        )
        record = SessionRecorder(
            PostgresSessionRecorder(self.pool),
            self.object_storage,
            load_redaction_patterns(
                Path(
                    str(
                        resources.files("mission_control.domain.record") / "redaction_patterns.toml"
                    )
                )
            ),
            clock.now,
            logging.getLogger("mission_control.record"),
            compiler.registries,
            starter.wake_command,
        )
        self.notebook = configured_notebook(settings.values.get("MC_NOTEBOOK_BINDING_FILE"))
        takeover = TakeoverDesk(
            PostgresPeople(self.pool), self.notebook, record.custody, starter.wake_command
        )
        commands = CommandDesk(
            PostgresRunLedger(self.pool), record.custody, starter.wake_command, settings.production
        )
        try:
            registry, self.snapshot = compose_registry(
                self.give_sources,
                (
                    *make_authoring_operations(draft),
                    *catalog_operations(catalog, str(table.version)),
                    *secret_operations(self.secrets, settings.production),
                    fit_entry(world, compiler, table),
                    *make_launch_operations(self.launch),
                    *command_entries(
                        commands.register_file,
                        commands.accept,
                        commands.configure_policy,
                        commands.money_account,
                        commands.read_command,
                    ),
                    ForkPlans(PostgresRunLedger(self.pool), record.custody).operation(),
                    *group_operations(
                        PostgresRunLedger(self.pool), record.custody, starter, starter.wake_command
                    ),
                    edit_operation(
                        OutputEdits(record.port, record.custody, starter.wake_command).confirm
                    ),
                    packet_operation(PostgresRunLedger(self.pool).task_round, compiler.registries),
                    review_operation(
                        PostgresRunLedger(self.pool).resolve_review, starter.wake_command
                    ),
                    *review_inputs(PostgresRunLedger(self.pool), record.custody),
                    *record_operations(record.port),
                    *person_operations(PostgresPeople(self.pool)),
                    *takeover_entries(takeover.inspect, takeover.begin, takeover.finish),
                    *entry_read_entries(
                        record.list_entries,
                        record.open_body,
                        record.read_output_revision,
                        record.read_output_body,
                        record.apply_request_answer,
                        record.read_stage_hold,
                    ),
                    *make_run_reads(
                        PostgresRunLedger(self.pool), compiler.registries, starter.wake_command
                    ),
                ),
                compiler.registries,
            )
        except RegistryError as error:
            refusal = edge_refusal(
                "INTERNAL_ERROR",
                PROCESS,
                why_key="registry_refused",
                entry=error.name or "",
                cause=error.reason,
            )
            raise RefusedToStart(refusal) from None
        refused = snapshot_refusal(self.snapshot, load_shipped())
        if refused is not None:
            raise RefusedToStart(refused)
        self.sources = StatusSources(
            snapshot=self.snapshot,
            oldest_client=RELEASE,
            production=settings.production,
            contract_version=self.contract_version,
            probes={
                "database": self.database_answers,
                "temporal": self.temporal.reachable,
                "object_storage": self.object_storage.reachable,
            },
        )
        grants = ScopedPrincipalGrants()
        self.dispatcher = OperationDispatcher(
            registry, self.build_verifier(grants), self.snapshot, {}, (grants,)
        )

    def give_sources(self) -> StatusSources:
        return self.sources

    def build_verifier(self, grants: ScopedPrincipalGrants) -> RequestVerifier:
        settings = self.settings
        jwks = settings.path("MC_ISSUER_JWKS")
        try:
            keys = LocalIssuerKeys.from_file(jwks, settings.issuer)
        except (OSError, ValueError) as error:
            raise unreadable(PROCESS, jwks, error) from None
        principals = PostgresPrincipalReads(self.pool)
        return RequestVerifier(
            PageCredentialKeys(keys, self.page_signer) if self.page_signer else keys,
            principals,
            grants,
            SystemClock(),
        )

    async def bind_contract_version(self, pool: AsyncpgLoginPool) -> str | None:
        version = await functions.contract_version(pool)
        if version is not None:
            self.launch.settings = replace(self.launch.settings, contract_version=str(version))
        return str(version) if version is not None else None

    async def contract_version(self) -> str | None:
        """`contract_version()`; None when it gives NULL, as when it does not answer."""
        version = await functions.contract_version(self.pool)
        return None if version is None else str(version)

    async def database_answers(self) -> bool:
        await functions.contract_version(self.pool)
        return True

    async def serve(self) -> int:
        health = Health()
        people = None
        page_routes = []
        if self.page_signer is not None and self.pages_origin:
            people = PeoplePages(
                self.dispatcher,
                PostgresPeople(self.pool),
                self.page_signer,
                PasskeyVerifier(self.pages_origin),
            )
            page_routes.extend(people.routes())
            page_routes.extend(NotebookPages(people, self.notebook).routes())
        api = ApiBinder(self.dispatcher, self.snapshot, people)
        mcp = McpBinder(self.dispatcher, self.snapshot)
        sockets = SocketIoBinder(self.dispatcher, self.pages_origin)
        app = sockets.wrap(make_app(health, [*api.routes(), *mcp.routes(), *page_routes]))
        startup = startup_of(
            PROCESS,
            (self.pool,),
            (self.object_storage_check, *self.provider_checks),
            read_version=self.bind_contract_version,
        )
        try:
            bind = self.settings.text(BINDS[PROCESS])
            return await run_process(PROCESS, app, bind, health, startup)
        finally:
            await self.pool.close()
            await self.close_storage()


async def serve(settings: ProcessSettings) -> int:
    installation_provider(settings)  # the default sandbox provider the compile and seal give
    return await ApiProcess(settings).serve()


def main() -> int:
    return start(PROCESS, serve)


if __name__ == "__main__":
    sys.exit(main())
