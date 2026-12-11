"""Build the operation list used by the API process and the registry snapshot tool.

Build handlers for the API's services and publish the same domain specs offline.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from mission_control.adapters.postgres.postgres_people import PostgresPeople
from mission_control.adapters.postgres.postgres_run_ledger import PostgresRunLedger
from mission_control.adapters.temporal.run_starter import TemporalRunStarter
from mission_control.application.access.access_handlers import AccessHandlers
from mission_control.application.access.acts import PersonActs
from mission_control.application.access.principals import Principals
from mission_control.application.access.record_grants import RecordGrants
from mission_control.application.access.secrets import TenantSecrets
from mission_control.application.catalog.catalog_handlers import CatalogHandlers
from mission_control.application.catalog.items import ItemStore
from mission_control.application.catalog.search import CatalogSearch
from mission_control.application.control.control_handlers import ControlHandlers
from mission_control.application.control.forks import ForkGroups
from mission_control.application.control.review_desk import ReviewDesk
from mission_control.application.control.run_control import RunControl
from mission_control.application.domains import DOMAINS
from mission_control.application.edge.show_status import InstallationStatus, StatusSources
from mission_control.application.engine.fork_plans import ForkPlans
from mission_control.application.engine.output_edits import OutputEdits
from mission_control.application.engine.steering import CommandDesk
from mission_control.application.launch.launch_gate import LaunchGate
from mission_control.application.launch.launch_handlers import LaunchHandlers
from mission_control.application.people.secrets_module import SecretsModule
from mission_control.application.people.takeover import TakeoverDesk
from mission_control.application.ports.principal_revoker_port import PrincipalRevokerPort
from mission_control.application.ports.secret_store_port import SecretStorePort
from mission_control.application.record.session_recorder import SessionRecorder
from mission_control.application.refusals import RefusalFactory
from mission_control.application.run.run_handlers import RunHandlers
from mission_control.application.run.run_reader import RunReader
from mission_control.application.system.system_handlers import SystemHandlers
from mission_control.application.workflow.draft_compiler import DraftCompiler
from mission_control.application.workflow.fit import StageFit
from mission_control.application.workflow.publication import WorkflowPublisher
from mission_control.application.workflow.workflow_composer import WorkflowComposer
from mission_control.application.workflow.workflow_handlers import WorkflowHandlers
from mission_control.domain.engine.compiler import Compiler, CompilerRegistries, release_registries
from mission_control.domain.surface.edge_types import (
    OperationEntry,
    RegistrySnapshot,
)
from mission_control.domain.surface.materialize import materialize
from mission_control.domain.surface.operation_registry import (
    OperationRegistry,
    compiler_code_facts,
)
from mission_control.release import RELEASE


@dataclass(frozen=True, kw_only=True)
class OperationServices:
    """The services the operations' handlers call, built once by the API process.

    Used by: operation_entries. Built by: ApiProcess.__init__.
    """

    # Read status lazily because it includes the snapshot this list builds.
    status: Callable[[], StatusSources]
    drafts: DraftCompiler
    items: ItemStore
    search: CatalogSearch
    publisher: WorkflowPublisher
    stage_fit: StageFit
    secrets: SecretsModule
    secret_store: SecretStorePort
    production: bool
    compiler: Compiler
    launch: LaunchGate
    launch_rows: PrincipalRevokerPort
    commands: CommandDesk
    run_ledger: PostgresRunLedger
    record: SessionRecorder
    refusals: RefusalFactory
    starter: TemporalRunStarter
    people: PostgresPeople
    takeover: TakeoverDesk


def operation_entries(
    services: OperationServices | None, *, file_exists: Callable[[str], bool] | None = None
) -> tuple[OperationEntry, ...]:
    """Return every operation the API serves, each with its handler.

    Args:
        services: the services the API process built; None to list the operations for their
            facts alone (`./dev docs`), when no handler can run.
        file_exists: Check repository paths during offline publication.

    Returns:
        One entry per operation; `compose_registry` holds them to the registry's rules.
    """
    registries = release_registries() if services is None else services.compiler.registries
    codes = {facts.code for facts in compiler_code_facts(registries)}
    handlers = build_handlers(services) if services is not None else None
    return materialize(DOMAINS, codes, handlers, file_exists=file_exists)


def build_handlers(built: OperationServices) -> dict[str, object]:
    """Bind each domain's handlers to the API's services."""
    ledger, record, starter = built.run_ledger, built.record, built.starter
    return {
        "access": AccessHandlers(
            secrets=TenantSecrets(built.secrets, built.secret_store, built.production),
            acts=PersonActs(built.people),
            grants=RecordGrants(record.port),
            principals=Principals(built.launch_rows),
        ),
        "system": SystemHandlers(InstallationStatus(built.status)),
        "catalog": CatalogHandlers(
            items=built.items,
            search=built.search,
        ),
        "control": ControlHandlers(
            commands=built.commands,
            runs=RunControl(ledger, built.refusals, starter.wake_command),
            answers=record,
            reviews=ReviewDesk(ledger, ledger.resolve_review, record.custody, starter.wake_command),
            edits=OutputEdits(record.port, record.custody, starter.wake_command),
            plans=ForkPlans(ledger, record.custody),
            forks=ForkGroups(ledger, record.custody, starter, starter.wake_command),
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


def compose_registry(
    entries: Sequence[OperationEntry], registries: CompilerRegistries, release: str = RELEASE
) -> tuple[OperationRegistry, RegistrySnapshot]:
    """Register each operation and seal its published facts.

    Args:
        entries: Operations for this process or publication.
        registries: Compiler registries that own refusal codes.
        release: Version printed in the snapshot.

    Returns:
        The registry used for dispatch and its snapshot.

    Raises:
        RegistryError: An entry breaks a registry rule.
    """
    registry = OperationRegistry()
    for entry in entries:
        registry.register(entry)
    return registry, registry.snapshot(release, compiler_code_facts(registries))
