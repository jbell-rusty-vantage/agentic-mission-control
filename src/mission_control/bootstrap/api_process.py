"""The local API process (01 section 7.8).

The operation registry supplies the HTTP, MCP and CLI contracts. The API verifies the caller
against PostgreSQL, wires the compiler and launch gate to blob custody and the contract wrappers,
and starts a committed run through Temporal. A successful startup binds the database contract
version used when sealing a run configuration.
"""

from __future__ import annotations

import json
import logging
import sys
from importlib import resources

from mission_control.adapters.passkeys.passkey_verifier import PasskeyVerifier
from mission_control.application.domains import DOMAINS, PROFILES
from mission_control.application.edge.edge_codes import edge_refusal, log_event
from mission_control.application.edge.request_parse import mint_request_id
from mission_control.application.edge.startup import STARTUP_LOG, snapshot_refusal
from mission_control.bootstrap.process_settings import BINDS, ProcessSettings
from mission_control.bootstrap.services import (
    Services,
    bind_handlers,
    build_dispatcher,
    build_services,
)
from mission_control.bootstrap.serving import (
    RefusedToStart,
    installation_provider,
    make_startup_checks,
    run_entry_point,
    run_process,
)
from mission_control.bootstrap.startup_steps import startup_steps
from mission_control.domain.surface.edge_types import (
    ProcessName,
    RegistryError,
    RegistrySnapshot,
)
from mission_control.domain.surface.materialize import Operations, materialize
from mission_control.domain.surface.snapshot_file import snapshot_from_json
from mission_control.interfaces.http.api_binder import ApiBinder
from mission_control.interfaces.http.health import Health, make_app
from mission_control.interfaces.http.pages.notebook_pages import NotebookPages
from mission_control.interfaces.http.pages.people_pages import PeoplePages
from mission_control.interfaces.mcp.mcp_binder import McpBinder
from mission_control.interfaces.socketio.socketio_binder import SocketIoBinder
from mission_control.release import RELEASE

PROCESS: ProcessName = "api"


def read_shipped_snapshot() -> RegistrySnapshot | None:
    """Read the registry snapshot packaged with a cut release.

    Returns:
        The verified snapshot, or None for a development checkout.

    Raises:
        RefusedToStart: The file is missing, malformed or has the wrong hash.
    """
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


def bind_operations(services: Services) -> Operations:
    """Publish the specs first so status can report their hash, then bind all handlers.

    Args:
        services: The collaborators used by the domain handlers.

    Returns:
        The bound operations with the snapshot checked against the shipped release.

    Raises:
        RefusedToStart: A spec, registry entry or shipped snapshot is invalid.
    """
    registries = services.compiler.registries
    try:
        published = materialize(DOMAINS, registries).snapshot
        operations = materialize(
            DOMAINS, registries, bind_handlers(services, published), profiles=PROFILES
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
    refused = snapshot_refusal(operations.snapshot, read_shipped_snapshot())
    if refused is not None:
        raise RefusedToStart(refused)
    return operations


class ApiProcess:
    """Build the services once, bind domain operations, build the dispatcher and list startup steps.

    Health answers 503 until those steps pass, then 200. A refusal exits with one JSON
    line on stderr. Used by the API entry point and live acceptance probes.

    Spec: 01 §7.8, §9.5.
    """

    def __init__(self, settings: ProcessSettings) -> None:
        self.services = build_services(settings)
        self.operations = bind_operations(self.services)
        self.dispatcher = build_dispatcher(self.operations, self.services)
        self.startup = startup_steps(self.services)

    async def serve(self) -> int:
        """Mount the API surfaces and serve once the startup checks pass."""
        services = self.services
        health = Health()
        people = None
        page_routes = []
        if services.page_signer is not None and services.pages_origin:
            people = PeoplePages(
                self.dispatcher,
                services.people,
                services.page_signer,
                PasskeyVerifier(services.pages_origin),
            )
            page_routes.extend(people.routes())
            page_routes.extend(NotebookPages(people, services.notebook).routes())
        api = ApiBinder(self.dispatcher, self.operations, people)
        mcp = McpBinder(self.dispatcher, self.operations)
        sockets = SocketIoBinder(self.dispatcher, services.pages_origin)
        app = sockets.wrap(make_app(health, [*api.routes(), *mcp.routes(), *page_routes]))
        startup = make_startup_checks(
            PROCESS,
            (services.pool,),
            self.startup,
            read_version=services.contract.bind_contract_version,
        )
        try:
            bind = services.settings.text(BINDS[PROCESS])
            return await run_process(PROCESS, app, bind, health, startup)
        finally:
            await services.pool.close()
            await services.close_storage()


async def serve(settings: ProcessSettings) -> int:
    """Apply the sandbox provider setting and serve this API installation."""
    installation_provider(settings)  # the default sandbox provider the compile and seal give
    return await ApiProcess(settings).serve()


def main() -> int:
    """Run the API entry point and return its exit status."""
    return run_entry_point(PROCESS, serve)


if __name__ == "__main__":
    sys.exit(main())
