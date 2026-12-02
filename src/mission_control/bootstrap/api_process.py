"""The API process, `python -m mission_control.bootstrap.api_process` (01, 7.8 and 9.5).

It holds every surface a person, an agent or a service calls (R-01-2): the API's two route
families, the MCP server at `/mcp`, the Socket.IO namespace at `/socket.io`, and its health check,
all on `MC_API_BIND`. It connects to the database with `mc_api` alone (R-01-17) and is a Temporal
client only (R-01-3): at build step 1 it asks Temporal only whether it answers, for `show_status`.

Composition, in 9.5's order: the settings (A8, step 0, in `serving.start`); the registry, with
each specification's entry (`show_status`, 01's own); the codes of the snapshot, made from
`edge_codes.py` alone at build step 1 (an accepted stand-in, 01, 2.4, until the compiler's registry
of codes at step 2); `snapshot(RELEASE, codes)`, which seals the registry; in a cut release,
`snapshot_refusal` against the shipped file; the verifier over `LocalIssuerKeys`, `SeedPrincipals`
and `OwnerAuthority`; the dispatcher with no guard; the probes of `show_status`; then the start-up
checks and the serving.
"""

from __future__ import annotations

import json
import logging
import sys
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path

from mission_control.adapters.local.local_issuer_keys import LocalIssuerKeys
from mission_control.adapters.local.seed_principals import SeedFileRefused, SeedPrincipals
from mission_control.adapters.postgres.postgres_check_results import PostgresCheckResults
from mission_control.adapters.postgres.scope import AsyncpgLoginPool
from mission_control.adapters.postgres.wrappers import functions
from mission_control.adapters.temporal.temporal_client import TemporalClient
from mission_control.application.authoring.authoring_operations import (
    compiler_code_facts,
    make_authoring_operations,
)
from mission_control.application.authoring.draft_check import DraftCheck, NoWindowComposer
from mission_control.application.authoring.fit import fit_entry
from mission_control.application.authoring.provider_source import check_provider_runnable
from mission_control.application.authoring.seed_catalog import SHIPPED_SEED_DIR, SeedCatalog
from mission_control.application.authoring.world_reader import WorldReader
from mission_control.application.edge.edge_codes import edge_refusal, log_event
from mission_control.application.edge.operation_dispatcher import OperationDispatcher
from mission_control.application.edge.owner_authority import OwnerAuthority
from mission_control.application.edge.request_parse import mint_request_id
from mission_control.application.edge.request_verifier import RequestVerifier
from mission_control.application.edge.show_status import (
    PROBE_SECONDS,
    StatusSources,
    make_show_status,
    show_status_entry,
)
from mission_control.application.edge.startup import STARTUP_LOG, snapshot_refusal
from mission_control.bootstrap.process_settings import BINDS, ProcessSettings
from mission_control.bootstrap.provider_settings import configured_table, provider_start_refusal
from mission_control.bootstrap.serving import (
    RefusedToStart,
    object_storage_of,
    run_process,
    start,
    startup_of,
    unreadable,
)
from mission_control.domain.engine.compiler import Compiler, CompilerRegistries, release_registries
from mission_control.domain.engine.expressions.expression_evaluator import CelExpressionEvaluator
from mission_control.domain.search.provider_table import ProviderTableError, ProviderTableReader
from mission_control.domain.surface.edge_types import OperationEntry, ProcessName, RegistrySnapshot
from mission_control.domain.surface.operation_registry import (
    OperationRegistry,
    RegistryError,
    snapshot_from_json,
)
from mission_control.interfaces.http.api_binder import ApiBinder
from mission_control.interfaces.http.health import Health, make_app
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
        catalog = SeedCatalog(Path(settings.values.get("MC_SEED_DIR", SHIPPED_SEED_DIR)))
        table = configured_table(PROCESS, settings, compiler.registries)
        try:
            check_provider_runnable(catalog, table)
        except ProviderTableError as error:
            raise provider_start_refusal(compiler.registries, error) from None
        world = WorldReader(compiler, catalog, ProviderTableReader(table))
        draft = DraftCheck(
            world,
            compiler,
            NoWindowComposer(),
            self.object_storage,
            PostgresCheckResults(self.pool),
        )
        try:
            registry, self.snapshot = compose_registry(
                self.give_sources,
                (*make_authoring_operations(draft), fit_entry(world, compiler, table)),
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
        self.dispatcher = OperationDispatcher(
            registry, self.build_verifier(), self.snapshot, {}, ()
        )

    def give_sources(self) -> StatusSources:
        return self.sources

    def build_verifier(self) -> RequestVerifier:
        settings = self.settings
        jwks, seed = settings.path("MC_ISSUER_JWKS"), settings.path("MC_INSTALLATION_FILE")
        try:
            keys = LocalIssuerKeys.from_file(jwks, settings.issuer)
        except (OSError, ValueError) as error:
            raise unreadable(PROCESS, jwks, error) from None
        try:
            principals = SeedPrincipals.from_file(seed, settings.issuer)
        except (OSError, SeedFileRefused) as error:
            raise unreadable(PROCESS, seed, error) from None
        return RequestVerifier(keys, principals, OwnerAuthority(), SystemClock())

    async def contract_version(self) -> str | None:
        """`contract_version()`; None when it gives NULL, as when it does not answer."""
        version = await functions.contract_version(self.pool)
        return None if version is None else str(version)

    async def database_answers(self) -> bool:
        await functions.contract_version(self.pool)
        return True

    async def serve(self) -> int:
        health = Health()
        api = ApiBinder(self.dispatcher, self.snapshot)
        mcp = McpBinder(self.dispatcher, self.snapshot)
        sockets = SocketIoBinder(self.dispatcher)
        app = sockets.wrap(make_app(health, [*api.routes(), *mcp.routes()]))
        startup = startup_of(PROCESS, (self.pool,), (self.object_storage_check,))
        try:
            bind = self.settings.text(BINDS[PROCESS])
            return await run_process(PROCESS, app, bind, health, startup)
        finally:
            await self.pool.close()
            await self.close_storage()


async def serve(settings: ProcessSettings) -> int:
    return await ApiProcess(settings).serve()


def main() -> int:
    return start(PROCESS, serve)


if __name__ == "__main__":
    sys.exit(main())
