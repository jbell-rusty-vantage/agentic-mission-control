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
from datetime import UTC, datetime
from importlib import resources

from mission_control.adapters.local.local_issuer_keys import LocalIssuerKeys
from mission_control.adapters.local.seed_principals import SeedFileRefused, SeedPrincipals
from mission_control.adapters.postgres.scope import AsyncpgLoginPool
from mission_control.adapters.postgres.wrappers import functions
from mission_control.adapters.storage.object_storage_probe import (
    KEY_FILE,
    ObjectStorageEndpoint,
    ObjectStorageProbe,
)
from mission_control.adapters.temporal.temporal_client import TemporalClient
from mission_control.application.edge.edge_codes import (
    edge_code_facts,
    edge_refusal,
    log_event,
    request_invalid,
    why_of,
)
from mission_control.application.edge.operation_dispatcher import OperationDispatcher
from mission_control.application.edge.owner_authority import OwnerAuthority
from mission_control.application.edge.request_verifier import RequestVerifier
from mission_control.application.edge.show_status import (
    PROBE_SECONDS,
    StatusSources,
    make_show_status,
    show_status_entry,
)
from mission_control.application.edge.startup import (
    object_storage_check,
    snapshot_refusal,
    startup_checks,
)
from mission_control.bootstrap.serving import RefusedToStart, run_process, start
from mission_control.bootstrap.settings import BINDS, ProcessSettings
from mission_control.domain.surface.edge_types import ProcessName, Refusal, RegistrySnapshot
from mission_control.domain.surface.operation_registry import (
    OperationRegistry,
    RegistryError,
    snapshot_from_json,
)
from mission_control.interfaces.http.api_binder import ApiBinder
from mission_control.interfaces.http.health import Health, make_app
from mission_control.interfaces.mcp.mcp_binder import McpBinder
from mission_control.interfaces.socketio.socketio_binder import SocketIoBinder
from mission_control.release import CONTRACT_BELOW, CONTRACT_MIN, RELEASE

PROCESS: ProcessName = "api"
_LOG = logging.getLogger("mission_control.startup")


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(UTC)


def unreadable(path: object, error: Exception) -> RefusedToStart:
    """A file the process needs and cannot read: refused, and the cause written to the log."""
    log_event(
        "start_refused",
        level=logging.ERROR,
        logger=_LOG,
        process=PROCESS,
        file=str(path),
        fault=type(error).__name__,
        detail=str(error),
    )
    return RefusedToStart(request_invalid(PROCESS, "document_unreadable", path=str(path)))


def load_shipped() -> RegistrySnapshot | None:
    """The snapshot a cut release ships, `mission_control/shipped/registry.json`, its hash
    computed again by `snapshot_from_json`; None at the release `dev`, where nothing is shipped
    (A2). A file that is missing, or whose hash is not its own, refuses the start."""
    if RELEASE == "dev":
        return None
    shipped = resources.files("mission_control") / "shipped" / "registry.json"
    try:
        return snapshot_from_json(json.loads(shipped.read_text(encoding="utf-8")))
    except (OSError, ValueError) as error:
        refusal = edge_refusal(
            "INTERNAL_ERROR",
            PROCESS,
            why_key="shipped_snapshot_unreadable",
            path=str(shipped),
            cause=str(error),
        )
        raise RefusedToStart(refusal) from None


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
        try:
            endpoint = ObjectStorageEndpoint.from_settings(settings.values)
        except (OSError, ValueError) as error:
            raise unreadable(settings.text(KEY_FILE), error) from None
        self.object_storage = ObjectStorageProbe(endpoint, PROBE_SECONDS)
        registry = OperationRegistry()
        try:
            registry.register(show_status_entry(make_show_status(self.give_sources)))
            self.snapshot = registry.snapshot(RELEASE, edge_code_facts())
        except RegistryError as error:
            why = why_of("registry_refused", name=error.name or "", reason=error.reason)
            refusal = edge_refusal("INTERNAL_ERROR", PROCESS, why=why)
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
            raise unreadable(jwks, error) from None
        try:
            principals = SeedPrincipals.from_file(seed, settings.issuer)
        except (OSError, SeedFileRefused) as error:
            raise unreadable(seed, error) from None
        return RequestVerifier(keys, principals, OwnerAuthority(), SystemClock())

    async def contract_version(self) -> str | None:
        return str(await functions.contract_version(self.pool))

    async def database_answers(self) -> bool:
        await functions.contract_version(self.pool)
        return True

    async def startup(self) -> tuple[Refusal, ...]:
        return await startup_checks(
            PROCESS,
            (self.pool,),
            (object_storage_check(PROCESS, self.object_storage.reachable),),
            environment=self.settings.values,
            read_version=functions.contract_version,
            minimum=CONTRACT_MIN,
            below=CONTRACT_BELOW,
        )

    async def serve(self) -> int:
        health = Health()
        api = ApiBinder(self.dispatcher, self.snapshot)
        mcp = McpBinder(self.dispatcher, self.snapshot)
        sockets = SocketIoBinder(self.dispatcher)
        app = sockets.wrap(make_app(health, [*api.routes(), *mcp.routes()]))
        try:
            return await run_process(app, self.settings.text(BINDS[PROCESS]), health, self.startup)
        finally:
            await self.pool.close()
            await self.object_storage.close()


async def serve(settings: ProcessSettings) -> int:
    return await ApiProcess(settings).serve()


def main() -> int:
    return start(PROCESS, serve)


if __name__ == "__main__":
    sys.exit(main())
