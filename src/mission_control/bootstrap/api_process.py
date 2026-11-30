"""The API process, `python -m mission_control.bootstrap.api_process` (01, 7.8 and 9.5).

It holds every surface a person, an agent or a service calls (R-01-2): the API's two route
families, the MCP server at `/mcp`, the Socket.IO namespace at `/socket.io`, and its health check,
all on `MC_API_BIND`. It connects to the
database with `mc_api` alone (R-01-17) and is a Temporal client only (R-01-3): at build step 1 it
asks Temporal only whether it answers, for `show_status`.

Composition, in 9.5's order: the settings (A8, step 0); the registry, with each specification's
entry (`show_status`, 01's own); the codes of the snapshot, made from `edge_codes.py` alone at build
step 1 (an accepted stand-in, 01, 2.4, until the compiler's registry of codes at step 2);
`snapshot(RELEASE, codes)`, which seals the registry; in a cut release, `snapshot_refusal` against
the shipped file; the verifier over `LocalIssuerKeys`, `SeedPrincipals` and `OwnerAuthority`; the
dispatcher with no guard; the probes of `show_status`; then the start-up checks and the serving.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from collections.abc import Mapping
from datetime import UTC, datetime
from importlib import resources

from mission_control.adapters.local.local_issuer_keys import LocalIssuerKeys
from mission_control.adapters.local.seed_principals import SeedFileRefused, SeedPrincipals
from mission_control.adapters.postgres.scope import AsyncpgLoginPool
from mission_control.adapters.postgres.wrappers import functions
from mission_control.adapters.storage.object_storage_probe import ObjectStorageProbe
from mission_control.adapters.temporal.temporal_client import TemporalClient
from mission_control.application.edge.edge_codes import edge_code_facts, edge_refusal
from mission_control.application.edge.operation_dispatcher import OperationDispatcher
from mission_control.application.edge.owner_authority import OwnerAuthority
from mission_control.application.edge.request_verifier import RequestVerifier
from mission_control.application.edge.show_status import (
    StatusSources,
    make_show_status,
    show_status_entry,
)
from mission_control.application.edge.startup import (
    NamedCheck,
    refusal_line,
    settings_refusals,
    snapshot_refusal,
    startup_checks,
)
from mission_control.bootstrap.settings import ProcessSettings, read_process_settings
from mission_control.domain.surface.edge_types import ProcessName, Refusal, RegistrySnapshot
from mission_control.domain.surface.operation_registry import (
    OperationRegistry,
    RegistryError,
    registry_hash,
    snapshot_from_json,
)
from mission_control.interfaces.http.api_binder import ApiBinder
from mission_control.interfaces.http.health import Health, configure_log, make_app, run_process
from mission_control.interfaces.mcp.mcp_binder import McpBinder
from mission_control.interfaces.socketio.socketio_binder import SocketIoBinder
from mission_control.release import CONTRACT_BELOW, CONTRACT_MIN, RELEASE

PROCESS: ProcessName = "api"


class Refused(Exception):
    """A refusal before the process serves: printed, then exit 1."""

    def __init__(self, refusal: Refusal) -> None:
        super().__init__(refusal.why)
        self.refusal = refusal


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(UTC)


def load_shipped() -> RegistrySnapshot | None:
    """The snapshot a cut release ships, `mission_control/shipped/registry.json`, its hash
    computed again; None at the release `dev`, where nothing is shipped (A2)."""
    if RELEASE == "dev":
        return None
    shipped = resources.files("mission_control") / "shipped" / "registry.json"
    snapshot = snapshot_from_json(json.loads(shipped.read_text(encoding="utf-8")))
    if registry_hash(snapshot.entries, snapshot.codes) != snapshot.registry_hash:
        why = "The shipped snapshot's `registry_hash` is not the hash of its entries and codes."
        raise Refused(edge_refusal("INTERNAL_ERROR", PROCESS, why=why))
    return snapshot


class ApiProcess:
    """The modules of the API process, built in 9.5's order."""

    def __init__(self, settings: ProcessSettings, environment: Mapping[str, str]) -> None:
        self.settings = settings
        self.environment = environment
        self.pool = AsyncpgLoginPool("mc_api", settings.database_urls["mc_api"])
        assert settings.temporal_address is not None and settings.temporal_namespace is not None
        assert settings.object_storage is not None
        self.temporal = TemporalClient(settings.temporal_address, settings.temporal_namespace)
        self.object_storage = ObjectStorageProbe(settings.object_storage)
        self.sources: StatusSources | None = None
        registry = OperationRegistry()
        try:
            registry.register(show_status_entry(make_show_status(self.give_sources)))
            self.snapshot = registry.snapshot(RELEASE, edge_code_facts())
        except RegistryError as error:
            why = f"The operation registry refused an entry: {error}."
            raise Refused(edge_refusal("INTERNAL_ERROR", PROCESS, why=why)) from None
        refused = snapshot_refusal(self.snapshot, load_shipped())
        if refused is not None:
            raise Refused(refused)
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
        verifier = self.build_verifier()
        self.dispatcher = OperationDispatcher(registry, verifier, self.snapshot, {}, ())

    def give_sources(self) -> StatusSources:
        assert self.sources is not None  # built before the process serves
        return self.sources

    def build_verifier(self) -> RequestVerifier:
        settings = self.settings
        assert settings.issuer is not None
        assert settings.issuer_jwks is not None and settings.installation_file is not None
        try:
            keys = LocalIssuerKeys.from_file(settings.issuer_jwks, settings.issuer)
        except (OSError, ValueError):
            why = f"The file `{settings.issuer_jwks}` could not be read."
            raise Refused(
                edge_refusal("REQUEST_INVALID", PROCESS, reason="document_unreadable", why=why)
            ) from None
        try:
            principals = SeedPrincipals.from_file(settings.installation_file, settings.issuer)
        except (OSError, SeedFileRefused):
            why = f"The file `{settings.installation_file}` could not be read."
            raise Refused(
                edge_refusal("REQUEST_INVALID", PROCESS, reason="document_unreadable", why=why)
            ) from None
        return RequestVerifier(keys, principals, OwnerAuthority(), SystemClock())

    async def contract_version(self) -> str | None:
        return str(await functions.contract_version(self.pool))

    async def database_answers(self) -> bool:
        await functions.contract_version(self.pool)
        return True

    async def object_storage_check(self) -> Refusal | None:
        """The object storage check of build step 1 (7.8); 07's Blob custody's from step 2."""
        if await self.object_storage.reachable():
            return None
        return edge_refusal("STORE_UNAVAILABLE", PROCESS, reason="object_storage")

    async def startup(self) -> tuple[Refusal, ...]:
        return await startup_checks(
            PROCESS,
            (self.pool,),
            (NamedCheck("object_storage", self.object_storage_check),),
            environment=self.environment,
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
            return await run_process(app, self.settings.bind, health, self.startup)
        finally:
            await self.pool.close()
            await self.object_storage.close()


def main() -> int:
    configure_log()
    environment = dict(os.environ)
    refused = settings_refusals(PROCESS, environment)
    if refused:
        sys.stderr.write(refusal_line(refused) + "\n")
        return 1
    try:
        process = ApiProcess(read_process_settings(PROCESS, environment), environment)
    except Refused as error:
        sys.stderr.write(refusal_line((error.refusal,)) + "\n")
        return 1
    return asyncio.run(process.serve())


if __name__ == "__main__":
    sys.exit(main())
