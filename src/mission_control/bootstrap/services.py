"""Build the API services and bind them to domain handlers and the dispatcher.

ApiProcess and its acceptance probes share this wiring for PostgreSQL, Temporal and blob custody.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from functools import cached_property
from importlib import resources
from pathlib import Path

from mission_control.adapters.local.ceremony_signer import CeremonySigner, PageCredentialKeys
from mission_control.adapters.local.clock import SystemClock
from mission_control.adapters.local.contract_schema_cutter import ContractSchemaCutter
from mission_control.adapters.local.export_routes import ExportRoutes
from mission_control.adapters.local.import_sources import LocalImportSources
from mission_control.adapters.local.installation_seed import SeedFile
from mission_control.adapters.local.local_issuer_keys import LocalIssuerKeys, read_issuer_key
from mission_control.adapters.local.publication_lookup import PublicationLookup
from mission_control.adapters.local.workspace_notebook import WorkspaceNotebook
from mission_control.adapters.local.workspace_notebook import configured as configured_notebook
from mission_control.adapters.mcp.mcp_server_client import McpServerClient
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
from mission_control.application.access.access_handlers import AccessHandlers
from mission_control.application.access.acts import PersonActs
from mission_control.application.access.principals import Principals
from mission_control.application.access.record_grants import RecordGrants
from mission_control.application.access.secrets import TenantSecrets
from mission_control.application.catalog.catalog_handlers import CatalogHandlers
from mission_control.application.catalog.importing import CatalogImport
from mission_control.application.catalog.items import ItemStore
from mission_control.application.catalog.providers import ProviderCatalog
from mission_control.application.catalog.search import CatalogSearch
from mission_control.application.catalog.seed import SeedLoader
from mission_control.application.control.control_handlers import ControlHandlers
from mission_control.application.control.control_surface import CONTROL_COMMAND
from mission_control.application.control.forks import ForkGroups
from mission_control.application.control.review_desk import ReviewDesk
from mission_control.application.control.run_control import RunControl
from mission_control.application.domains import DOMAINS
from mission_control.application.edge.operation_dispatcher import OperationDispatcher
from mission_control.application.edge.request_verifier import RequestVerifier
from mission_control.application.edge.scoped_principal_grants import ScopedPrincipalGrants
from mission_control.application.edge.show_status import (
    PROBE_SECONDS,
    InstallationStatus,
    StatusSources,
)
from mission_control.application.edge.startup import NamedCheck
from mission_control.application.engine.fork_plans import ForkPlans
from mission_control.application.engine.output_edits import OutputEdits
from mission_control.application.engine.steering import CommandDesk
from mission_control.application.launch.launch_gate import LaunchGate
from mission_control.application.launch.launch_handlers import LaunchHandlers
from mission_control.application.launch.launch_surface import LAUNCH_START
from mission_control.application.people.sandbox_world import SandboxWorld
from mission_control.application.people.secrets_module import SecretsModule
from mission_control.application.people.takeover import TakeoverDesk
from mission_control.application.record.blob_custody import BlobCustody
from mission_control.application.record.session_recorder import SessionRecorder
from mission_control.application.refusals import RefusalFactory
from mission_control.application.run.run_handlers import RunHandlers
from mission_control.application.run.run_reader import RunReader
from mission_control.application.system.system_handlers import SystemHandlers
from mission_control.application.workflow.draft_compiler import DraftCompiler, NoWindowComposer
from mission_control.application.workflow.fit import StageFit
from mission_control.application.workflow.hook_routes import HookRoutes
from mission_control.application.workflow.publication import WorkflowPublisher
from mission_control.application.workflow.workflow_composer import WorkflowComposer
from mission_control.application.workflow.workflow_handlers import WorkflowHandlers
from mission_control.application.workflow.world_reader import WorldReader
from mission_control.bootstrap.install import read_seed
from mission_control.bootstrap.knowledge import knowledge_catalog
from mission_control.bootstrap.process_settings import ProcessSettings
from mission_control.bootstrap.provider_settings import (
    configured_table,
)
from mission_control.bootstrap.serving import (
    RefusedToStart,
    build_object_storage,
)
from mission_control.domain.engine.compiler import Compiler, release_registries
from mission_control.domain.engine.expressions.expression_evaluator import CelExpressionEvaluator
from mission_control.domain.engine.scheduler.scheduler import CURRENT_SCHEDULER
from mission_control.domain.launch.launch_types import LaunchSettings
from mission_control.domain.record.redaction import load_redaction_patterns
from mission_control.domain.sandbox.schema_workspace import use_schema_scopes
from mission_control.domain.search.provider_table import (
    ProviderTable,
    ProviderTableReader,
)
from mission_control.domain.surface.edge_types import (
    RegistrySnapshot,
)
from mission_control.domain.surface.materialize import (
    Operations,
    signed_operations,
)
from mission_control.release import RELEASE


@dataclass(frozen=True)
class DatabaseContract:
    """Read the database version for status and bind it to the launch gate before serving."""

    pool: AsyncpgLoginPool
    launch: LaunchGate

    async def bind_contract_version(self, pool: AsyncpgLoginPool) -> str | None:
        """Record the version that sealed configurations will carry."""
        version = await functions.contract_version(pool)
        if version is not None:
            self.launch.settings = replace(self.launch.settings, contract_version=str(version))
        return str(version) if version is not None else None

    async def contract_version(self) -> str | None:
        """`contract_version()`; None when it gives NULL, as when it does not answer."""
        version = await functions.contract_version(self.pool)
        return None if version is None else str(version)

    async def database_answers(self) -> bool:
        """Probe the database through its contract function."""
        await functions.contract_version(self.pool)
        return True


@dataclass(frozen=True, kw_only=True)
class Services:
    """API collaborators shared by operation handlers, startup steps and page routes."""

    settings: ProcessSettings
    pool: AsyncpgLoginPool
    temporal: TemporalClient
    object_storage: BlobCustody
    object_storage_check: NamedCheck
    close_storage: Callable[[], Awaitable[None]]
    installation: SeedFile
    seed: SeedLoader
    development_seed: Path | None
    provider_table: ProviderTable
    world: WorldReader
    clock: SystemClock
    notebook: WorkspaceNotebook | None
    page_signer: CeremonySigner | None
    pages_origin: str | None
    grants: ScopedPrincipalGrants
    contract: DatabaseContract
    drafts: DraftCompiler
    items: ItemStore
    search: CatalogSearch
    import_sources: LocalImportSources
    publisher: WorkflowPublisher
    stage_fit: StageFit
    secrets: SecretsModule
    secret_store: PostgresSecretStore
    compiler: Compiler
    launch: LaunchGate
    launch_rows: PostgresLaunchGate
    commands: CommandDesk
    run_ledger: PostgresRunLedger
    record: SessionRecorder
    refusals: RefusalFactory
    starter: TemporalRunStarter
    people: PostgresPeople
    takeover: TakeoverDesk

    @cached_property
    def verifier(self) -> RequestVerifier:
        """Read the issuer keys once, after registry checks, preserving refusal order."""
        jwks = self.settings.path("MC_ISSUER_JWKS")
        try:
            keys = LocalIssuerKeys.from_file(jwks, self.settings.issuer)
        except (OSError, ValueError) as error:
            raise RefusedToStart.unreadable_file("api", jwks, error) from None
        return RequestVerifier(
            PageCredentialKeys(keys, self.page_signer) if self.page_signer else keys,
            PostgresPrincipalReads(self.pool),
            self.grants,
            self.clock,
        )


def _page_signer(settings: ProcessSettings) -> CeremonySigner | None:
    if settings.values.get("MC_PAGES_ORIGIN") and "MC_PAGE_KEY_FILE" in settings.values:
        return CeremonySigner(settings.issuer, read_issuer_key(settings.path("MC_PAGE_KEY_FILE")))
    return None


def _world_reader(
    compiler: Compiler,
    items: ItemStore,
    table: ProviderTable,
    settings: ProcessSettings,
    installation: SeedFile,
    secrets: SecretsModule,
) -> WorldReader:
    world = WorldReader(compiler, items, ProviderTableReader(table))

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
            secrets,
            installation.application,
            [host for host in settings.values.get("MC_OWN_HOSTS", "").split(",") if host],
        ),
    )
    return world


def _session_recorder(
    pool: AsyncpgLoginPool,
    storage: BlobCustody,
    clock: SystemClock,
    compiler: Compiler,
    starter: TemporalRunStarter,
) -> SessionRecorder:
    return SessionRecorder(
        PostgresSessionRecorder(pool),
        storage,
        load_redaction_patterns(
            Path(str(resources.files("mission_control.domain.record") / "redaction_patterns.toml"))
        ),
        clock.now,
        logging.getLogger("mission_control.record"),
        compiler.registries,
        starter.wake_command,
    )


def build_services(settings: ProcessSettings) -> Services:
    """Build each API collaborator once and share its instance with every caller.

    Args:
        settings: Validated API settings.

    Returns:
        All collaborators for this process. The explicit keyword list records which
        instances the handlers, pages and startup steps share.
    """
    page_signer = _page_signer(settings)
    pool = AsyncpgLoginPool("mc_api", settings.login_url("mc_api"))
    temporal = TemporalClient(
        settings.text("MC_TEMPORAL_ADDRESS"),
        settings.text("MC_TEMPORAL_NAMESPACE"),
        PROBE_SECONDS,
    )
    object_storage, object_storage_check, close_storage = build_object_storage(
        "api", settings, pool
    )
    compiler = Compiler(
        release_registries(knowledge=knowledge_catalog(settings)), CelExpressionEvaluator()
    )
    installation = read_seed(settings.path("MC_INSTALLATION_FILE"), settings.installation)
    owner = installation.owner_principal
    secret_store = PostgresSecretStore(pool)
    secrets = SecretsModule(secret_store, ValueCipher(settings.path("MC_SECRETS_KEY_FILE")))
    table = configured_table("api", settings, compiler.registries)
    port = PostgresCatalog(pool)
    items = ItemStore(
        port,
        McpServerClient(
            settings.production, secrets, installation.application, settings.provider_proxy
        ),
        settings.production,
        owner,
    )
    search = CatalogSearch(port, table, str(table.version))
    # The sources catalog_import may read; none when the setting is absent.
    import_sources = LocalImportSources.load(
        settings.path("MC_IMPORT_SOURCES_FILE")
        if "MC_IMPORT_SOURCES_FILE" in settings.values
        else None
    )
    seed = SeedLoader(port, settings.production, owner)
    development_seed = settings.path("MC_SEED_DIR") if "MC_SEED_DIR" in settings.values else None

    world = _world_reader(compiler, items, table, settings, installation, secrets)
    refusals = RefusalFactory(compiler.registries)
    draft = DraftCompiler(
        world=world,
        compiler=compiler,
        window_composer=NoWindowComposer(),
        blobs=object_storage,
        results=PostgresCheckResults(pool),
        refusals=refusals,
    )
    clock = SystemClock()
    # A stage's schema workspace is cut from this checkout; the compile reads its scopes.
    schema_workspaces = (
        ContractSchemaCutter(settings.path("MC_SCHEMA_WORKSPACE_DIR"))
        if "MC_SCHEMA_WORKSPACE_DIR" in settings.values
        else None
    )
    use_schema_scopes(schema_workspaces.scopes() if schema_workspaces else ())
    starter = TemporalRunStarter(temporal.connect, settings.installation)
    launch_rows = PostgresLaunchGate(pool, compiler.registries)
    launch = LaunchGate(
        draft,
        items,
        object_storage,
        launch_rows,
        starter,
        clock,
        LaunchSettings(
            settings.installation, settings.text("MC_API_URL"), RELEASE, "", CURRENT_SCHEDULER
        ),
        schema_workspaces=schema_workspaces,
    )
    record = _session_recorder(pool, object_storage, clock, compiler, starter)
    notebook = configured_notebook(settings.values.get("MC_NOTEBOOK_BINDING_FILE"))
    people = PostgresPeople(pool, steer_operation=CONTROL_COMMAND.name)
    run_ledger = PostgresRunLedger(pool, start_operation=LAUNCH_START.name)
    takeover = TakeoverDesk(people, notebook, record.custody, starter.wake_command, refusals)
    commands = CommandDesk(run_ledger, record.custody, starter.wake_command, refusals)
    return Services(
        settings=settings,
        pool=pool,
        temporal=temporal,
        object_storage=object_storage,
        object_storage_check=object_storage_check,
        close_storage=close_storage,
        installation=installation,
        development_seed=development_seed,
        provider_table=table,
        seed=seed,
        world=world,
        clock=clock,
        notebook=notebook,
        page_signer=page_signer,
        pages_origin=settings.values.get("MC_PAGES_ORIGIN"),
        grants=ScopedPrincipalGrants(),
        contract=DatabaseContract(pool, launch),
        refusals=refusals,
        drafts=draft,
        items=items,
        search=search,
        import_sources=import_sources,
        publisher=WorkflowPublisher(
            launch_views=launch_rows,
            blobs=object_storage,
            items=items,
            registries=compiler.registries,
        ),
        stage_fit=StageFit(world=world, compiler=compiler, table=table, refusals=refusals),
        secrets=secrets,
        secret_store=secret_store,
        compiler=compiler,
        launch=launch,
        launch_rows=launch_rows,
        commands=commands,
        run_ledger=run_ledger,
        record=record,
        starter=starter,
        people=people,
        takeover=takeover,
    )


def bind_handlers(built: Services, published: RegistrySnapshot) -> dict[str, object]:
    """Bind each domain's handlers to the API's services."""
    ledger, record, starter = built.run_ledger, built.record, built.starter
    sources = StatusSources(
        snapshot=published,
        oldest_client=RELEASE,
        production=built.settings.production,
        contract_version=built.contract.contract_version,
        probes={
            "database": built.contract.database_answers,
            "temporal": built.temporal.reachable,
            "object_storage": built.object_storage.reachable,
        },
    )
    return {
        "access": AccessHandlers(
            secrets=TenantSecrets(built.secrets, built.secret_store, built.settings.production),
            acts=PersonActs(built.people, signed_operations(DOMAINS), built.refusals),
            grants=RecordGrants(record.port, built.refusals),
            principals=Principals(built.launch_rows),
        ),
        "system": SystemHandlers(InstallationStatus(sources)),
        "catalog": CatalogHandlers(
            items=built.items,
            search=built.search,
            imports=CatalogImport(built.items, built.import_sources, built.settings.production),
            providers=ProviderCatalog(built.provider_table),
        ),
        "control": ControlHandlers(
            commands=built.commands,
            runs=RunControl(ledger, built.refusals, starter.wake_command),
            answers=record,
            reviews=ReviewDesk(
                ledger, ledger.resolve_review, record.custody, starter.wake_command, built.refusals
            ),
            edits=OutputEdits(record.port, record.custody, starter.wake_command, built.refusals),
            plans=ForkPlans(ledger, record.custody, built.refusals),
            forks=ForkGroups(ledger, record.custody, starter, starter.wake_command, built.refusals),
            takeover=built.takeover,
        ),
        "launch": LaunchHandlers(built.launch),
        "run": RunHandlers(
            reader=RunReader(ledger, record.port, built.refusals),
            entries=record,
            commands=built.commands,
        ),
        "workflow": WorkflowHandlers(
            compiler=built.compiler,
            composer=WorkflowComposer(compiler=built.compiler, drafts=built.drafts),
            publisher=built.publisher,
            stage_fit=built.stage_fit,
        ),
    }


def build_dispatcher(operations: Operations, services: Services) -> OperationDispatcher:
    """Use the same scoped grants for credential verification and dispatch, and tell the edge
    whether the installation is marked for production (a spec's `self_outside_production`)."""
    return OperationDispatcher(
        operations,
        services.verifier,
        {},
        (services.grants,),
        read_contract=services.contract.contract_version,
        production=services.settings.production,
    )
