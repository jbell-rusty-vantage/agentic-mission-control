"""Build the operation list used by the API process and the registry snapshot tool.

Each factory binds the services its handlers will call. Domain specs replace these factories
one domain at a time, so publication and dispatch continue to share the same list.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import NoReturn, cast

from mission_control.adapters.postgres.postgres_people import PostgresPeople
from mission_control.adapters.postgres.postgres_run_ledger import PostgresRunLedger
from mission_control.adapters.temporal.run_starter import TemporalRunStarter
from mission_control.application.catalog.catalog_handlers import CatalogHandlers
from mission_control.application.catalog.items import ItemStore
from mission_control.application.catalog.search import CatalogSearch
from mission_control.application.domains import DOMAINS
from mission_control.application.edge.show_status import (
    StatusSources,
    make_show_status,
    show_status_entry,
)
from mission_control.application.engine.fork_groups import group_operations
from mission_control.application.engine.fork_plans import ForkPlans
from mission_control.application.engine.output_edits import OutputEdits, edit_operation
from mission_control.application.engine.review_inputs import review_inputs
from mission_control.application.engine.run_reads import make_run_reads
from mission_control.application.engine.steering import CommandDesk, command_entries
from mission_control.application.engine.task_rounds import review_operation
from mission_control.application.launch.launch_gate import LaunchGate
from mission_control.application.launch.launch_handlers import LaunchHandlers
from mission_control.application.launch.launch_operations import make_launch_operations
from mission_control.application.people.page_acts import person_operations
from mission_control.application.people.secret_operations import secret_operations
from mission_control.application.people.secrets_module import SecretsModule
from mission_control.application.people.takeover import TakeoverDesk, takeover_entries
from mission_control.application.record.entry_reads import entry_read_entries
from mission_control.application.record.record_stream import record_operations
from mission_control.application.record.session_recorder import SessionRecorder
from mission_control.application.refusals import RefusalFactory
from mission_control.application.run.run_handlers import RunHandlers
from mission_control.application.run.run_reader import RunReader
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
    production: bool
    compiler: Compiler
    launch: LaunchGate
    commands: CommandDesk
    run_ledger: PostgresRunLedger
    record: SessionRecorder
    refusals: RefusalFactory
    starter: TemporalRunStarter
    people: PostgresPeople
    takeover: TakeoverDesk


class _Unbound:
    """Stands in for every service when the operations are listed for their facts alone.

    `./dev docs` publishes the operations without building a service. Every factory below
    keeps its services in a handler and calls them only when a request is dispatched, so the
    published facts never touch them. Any attribute of an _Unbound is the same _Unbound, and
    calling it raises: no handler made from it can run.
    """

    def __getattr__(self, name: str) -> _Unbound:
        if name.startswith("__"):  # leave Python's own lookups (copy, pickle, ...) alone
            raise AttributeError(name)
        return self

    def __call__(self, *args: object, **kwargs: object) -> NoReturn:
        raise RuntimeError("the operations were listed for their facts; no service is bound")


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
    built = services if services is not None else cast(OperationServices, _Unbound())
    handlers = None
    registries = release_registries() if services is None else services.compiler.registries
    codes = {facts.code for facts in compiler_code_facts(registries)}
    if services is not None:
        handlers = {
            "catalog": CatalogHandlers(
                items=services.items,
                search=services.search,
            ),
            "launch": LaunchHandlers(built.launch),
            "run": RunHandlers(
                reader=RunReader(built.run_ledger, built.record.port, built.refusals),
                entries=built.record,
                commands=built.commands,
            ),
            "workflow": WorkflowHandlers(
                compiler=services.compiler,
                composer=WorkflowComposer(compiler=services.compiler, drafts=services.drafts),
                publisher=services.publisher,
                stage_fit=services.stage_fit,
            ),
        }
    ledger, record, starter = built.run_ledger, built.record, built.starter
    return (
        show_status_entry(make_show_status(built.status)),
        *materialize(DOMAINS, codes, handlers, file_exists=file_exists),
        *secret_operations(built.secrets, built.production),
        *make_launch_operations(built.launch),
        *command_entries(
            built.commands.register_file,
            built.commands.accept,
            built.commands.configure_policy,
            built.commands.read_command,
        ),
        ForkPlans(ledger, record.custody).operation(),
        *group_operations(ledger, record.custody, starter, starter.wake_command),
        edit_operation(OutputEdits(record.port, record.custody, starter.wake_command).confirm),
        review_operation(ledger.resolve_review, starter.wake_command),
        *review_inputs(ledger, record.custody),
        *record_operations(record.port),
        *person_operations(built.people),
        *takeover_entries(built.takeover.inspect, built.takeover.begin, built.takeover.finish),
        *entry_read_entries(record.apply_request_answer),
        *make_run_reads(ledger, built.compiler.registries, starter.wake_command),
    )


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
