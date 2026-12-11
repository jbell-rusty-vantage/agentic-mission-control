"""Bind the API process services to their domain handler objects."""

from __future__ import annotations

from collections.abc import Callable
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
from mission_control.domain.engine.compiler import Compiler


@dataclass(frozen=True, kw_only=True)
class OperationServices:
    """The services the operations' handlers call, built once by the API process.

    Used by: build_handlers. Built by: ApiProcess.__init__.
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
