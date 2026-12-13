"""Defect: the launch build breaks a part of the owner directives it reaches."""

import ast
import json
import subprocess
import tomllib
from datetime import UTC, datetime
from inspect import signature
from pathlib import Path
from typing import get_args
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from temporalio.converter import DataConverter
from tools.dev.registry_snapshot import make_snapshot

from mission_control.adapters.temporal.run_starter import TemporalRunStarter
from mission_control.application.edge.request_parse import ParseError, parse
from mission_control.application.edge.request_verifier import (
    PrincipalRow,
    RequestVerifier,
    VerifiedClaims,
)
from mission_control.application.edge.scoped_principal_grants import ScopedPrincipalGrants
from mission_control.application.engine.output_edits import EditRequest, OutputEdits
from mission_control.application.engine.run_reads import (
    ListUnitsRequest,
    PageSize,
)
from mission_control.application.engine.session_activities import (
    SessionActivities,
    SessionDriveContext,
)
from mission_control.application.engine.session_collaborators import GateMailbox
from mission_control.application.engine.tick import Tick
from mission_control.application.launch.launch_rows import LaunchScope
from mission_control.application.ports.provider_port import DriveContext
from mission_control.application.ports.run_ledger_port import AppliedWork, RunLedgerPort
from mission_control.application.refusals import RefusalFactory
from mission_control.application.workflow.hook_routes import HookRoutes
from mission_control.domain.engine.compiler.registry.release_registries import release_registries
from mission_control.domain.engine.unit_wire import (
    RunInput,
    TickInput,
    UnitGate,
    UnitRef,
    UnitStart,
)
from mission_control.domain.surface.edge_types import Actor, CallContext, Presented

ROOT = Path(__file__).resolve().parents[2]
APP = "src/mission_control/application"


@pytest.mark.asyncio
async def test_worker_requires_a_persisted_current_unit_for_session_io():
    unit = UnitRef(uuid4(), "sample", uuid4(), "research", 1)
    start = UnitStart(unit, "agent", "plan", "config", "", 0)
    units = AsyncMock()
    units.read_gate.return_value = UnitGate(False, None, None, None, None)
    custody = AsyncMock()
    record = AsyncMock()
    worker = SessionActivities({}, units, Mock(), record, custody, {})
    assert (await worker.prepare_session(start)).stop
    boundary = await GateMailbox(units, unit).at_boundary()
    assert boundary.run == "gone" and boundary.additions == ()
    assert [args.args for args in units.read_gate.await_args_list] == [(unit,), (unit,)]
    assert not custody.mock_calls and not record.mock_calls


@pytest.mark.asyncio
async def test_worker_record_reads_require_and_forward_explicit_keys():
    for drive in (DriveContext, SessionDriveContext):
        assert tuple(signature(drive.entries).parameters) == ("self", "kind", "keys")
        assert signature(drive.entries).parameters["keys"].default is signature(drive.entries).empty
    record = AsyncMock()
    context = SessionDriveContext(
        (), 0, None, None, 1, (1, 0), record, Mock(), Mock(), Mock(), Mock(), Mock()
    )
    for keys in ((), (("model", 2),)):
        assert await context.entries("call", keys) is record.entries.return_value
        record.entries.assert_awaited_once_with("call", keys)
        record.entries.reset_mock()


@pytest.mark.asyncio
async def test_hook_route_reads_return_only_requested_cells():
    table = Mock()
    cell = Mock(route="before_tool")
    table.row.return_value.cells = {"wanted": cell, "extra": Mock()}
    reader = HookRoutes(table)
    assert await reader.read(uuid4(), ()) == {}
    table.row.assert_not_called()
    assert await reader.read(uuid4(), ("provider/wanted",)) == {"provider/wanted": "before_tool"}
    table.row.assert_called_once_with("provider")


def test_session_workers_cannot_open_decision_transactions_or_dispatch_commands():
    for name in ("session_activities", "session_collaborators", "session_definitions"):
        tree = ast.parse((ROOT / APP / "engine" / f"{name}.py").read_text(encoding="utf-8"))
        imports = {node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        imports.update(
            alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.Import)
            for alias in node.names
        )
        assert not any(
            module.startswith(("asyncpg", "psycopg", "temporalio", "mission_control.adapters"))
            for module in imports
        )
        calls = {ast.unparse(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)}
        assert not any(
            call.endswith((".transaction", ".start_workflow", ".apply_decisions")) for call in calls
        )
        assert {c for c in calls if c.startswith("self.units.")} <= {
            "self.units.read_gate",
            "self.units.read_plan",
            "self.units.record_condition",
            # The unit consumes its generation mailbox. The coordinator accepts controls.
            "self.units.claim_commands",
            "self.units.mark_command_applied",
            "self.units.record_session_started",
        }


def test_every_file_in_split_directive_scopes_remains_registered():
    rows = tomllib.loads((ROOT / "directives.toml").read_text(encoding="utf-8"))["directive"]
    for directive, folder in (
        ("SD-1", "src/mission_control/adapters/temporal"),
        ("SD-43", f"{APP}/engine"),
        ("SD-103", f"{APP}/engine"),
        ("SD-149", f"{APP}/launch"),
    ):
        paths = {path for row in rows if row["id"] == directive for path in row["paths"]}
        folders = tuple(path.removesuffix("**") for path in paths if path.endswith("/**"))
        files = (
            subprocess.check_output(
                [
                    "git",
                    "ls-files",
                    "--cached",
                    "--others",
                    "--exclude-standard",
                    "-z",
                    "--",
                    folder,
                ],
                cwd=ROOT,
            )
            .decode()
            .split("\0")
        )
        missing = [
            file for file in files if file and file not in paths and not file.startswith(folders)
        ]
        assert not missing, (directive, missing)


@pytest.mark.asyncio
async def test_starter_submits_only_run_identity_to_temporal():
    assert not (ROOT / "src/mission_control/adapters/temporal/submission.py").exists()
    client = AsyncMock()
    starter = TemporalRunStarter(AsyncMock(return_value=client), "local")
    value = RunInput(uuid4(), uuid4(), "sample", "")
    assert await starter.start(value) == "started"
    (workflow, argument), options = client.start_workflow.await_args
    assert workflow == "mc.run.v2"
    (payload,) = await DataConverter.default.encode([argument])
    assert json.loads(payload.data) == {
        "run_id": str(value.run_id),
        "tenant": str(value.tenant),
        "application": "sample",
        "prefix": "",
    }
    assert set(options) == {
        "id",
        "task_queue",
        "id_reuse_policy",
        "id_conflict_policy",
        "search_attributes",
        "static_summary",
    }
    assert options["static_summary"] == "run"
    assert {pair.key.name: pair.value for pair in options["search_attributes"]} == {
        "McRun": str(value.run_id),
        "McAddress": "",
        "McKind": "run",
    }


def test_run_projections_have_only_scoped_read_calls():
    names = {"run_show", "run_units", "control_stop", "control_extend_limit"}
    entries = [entry for entry in make_snapshot().entries.values() if entry.name in names]
    assert {(entry.mode, entry.name) for entry in entries if entry.mode == "read"} == {
        ("read", "run_show"),
        ("read", "run_units"),
    }
    acts = {entry.name: entry for entry in entries if entry.mode == "act"}
    assert set(acts) == {"control_stop", "control_extend_limit"}
    assert all(entry.person_only and set(entry.principals) == {"person"} for entry in acts.values())
    # control_stop gained its missionctl command with the rename (U16); neither is an MCP tool.
    assert {name: set(entry.surfaces) for name, entry in acts.items()} == {
        "control_stop": {"api", "cli"},
        "control_extend_limit": {"api"},
    }
    assert get_args(PageSize) == (25, 100, 500)
    # These read handlers must never open a decision transaction, accept a command, or do I/O
    # outside the projection port. The PostgreSQL implementation uses generated read wrappers.
    for source, functions in (
        (
            f"{APP}/run/run_reader.py",
            {
                "show_run": {"self.rows.show_run", "scope_of", "self.refusals.make"},
                "list_units": {"self.rows.list_units", "scope_of", "self.refusals.make"},
            },
        ),
        (
            "src/mission_control/adapters/postgres/postgres_run_reads.py",
            {
                "show_run": {
                    "self.run_overview",
                    "functions.read_export_deliveries",
                    "Scope",
                    "TypeAdapter",
                    "TypeAdapter(tuple[PublicationStatus, ...]).validate_python",
                    "replace",
                },
                "list_units": {
                    "self.run_units",
                    "self.run_overview",
                    "ListUnitsReply",
                    "Page",
                    "len",
                },
                "run_overview": {
                    "reads.run_overview",
                    "Scope",
                    "TypeAdapter",
                    "TypeAdapter(ShowRunReply).validate_python",
                    "asdict",
                },
                "run_units": {
                    "reads.run_units",
                    "Scope",
                    "TypeAdapter",
                    "TypeAdapter(UnitLine).validate_python",
                    "asdict",
                    "tuple",
                },
            },
        ),
    ):
        module = ast.parse((ROOT / source).read_text(encoding="utf-8"))
        for name, allowed in functions.items():
            implementations = [
                fn
                for fn in ast.walk(module)
                if isinstance(fn, ast.AsyncFunctionDef)
                and fn.name == name
                and not all(isinstance(statement, ast.Expr) for statement in fn.body)
            ]
            assert len(implementations) == 1
            called = {
                ast.unparse(node.func)
                for node in ast.walk(implementations[0])
                if isinstance(node, ast.Call)
            }
            assert called == allowed, (source, name, called ^ allowed)


def test_unbuilt_service_and_remote_launch_have_no_agent_entry():
    entries = {entry.name: entry for entry in make_snapshot().entries.values()}
    launch = entries["launch_start"].owner  # the launch domain's title
    assert {e.name for e in entries.values() if e.owner == launch and e.mode == "act"} == {
        "launch_submit",
        "launch_approve",
        "launch_revoke_approval",
        "launch_start",
    }
    start, submit = entries["launch_start"], entries["launch_submit"]
    assert set(start.principals) == set(submit.principals) == {"agent", "person"}
    assert set(entries["launch_approve"].principals) == {"person"}
    assert set(entries["launch_approve"].surfaces) == {"api", "page"}
    assert entries["access_revoke_principal"].person_only
    assert set(entries["access_revoke_principal"].principals) == {"person"}
    assert entries["workflow_publish"].person_only
    assert set(entries["workflow_publish"].principals) == {"person"}
    assert set(entries["workflow_publish"].surfaces) == {"api", "cli"}  # its command since U16
    assert set(start.request_schema["properties"]) == {"run_id"}


def test_replaced_admission_modules_cannot_expose_unbounded_reads():
    for path in ("coordinator/coordinator_launch.py", "missions/admission.py"):
        assert not (ROOT / APP / path).exists()


@pytest.mark.asyncio
@pytest.mark.parametrize("operations", [None, ("run_units",)])
async def test_authenticated_agent_cannot_request_an_unbounded_units_read(operations):
    tenant, agent, owner = uuid4(), uuid4(), uuid4()
    keys, principals, clock = Mock(), AsyncMock(), Mock()
    keys.verify.return_value = VerifiedClaims("local", "agent", ("local", "owner"))
    principals.by_subject.side_effect = [
        PrincipalRow(agent, "agent", tenant, "sample", False, operations),
        PrincipalRow(owner, "person", tenant, "sample", False),
    ]
    authority = ScopedPrincipalGrants()
    clock.now.return_value = datetime(2026, 1, 1, tzinfo=UTC)
    verifier = RequestVerifier(keys, principals, authority, clock)
    context = await verifier.verify(Presented("token", "api", None, "req"), "req", "run_units")
    assert isinstance(context, CallContext)
    assert principals.by_subject.await_count == 2
    assert context.authority_reader.allows("run_units")
    assert context.actor_chain[-1].kind == "agent" and context.subject == owner
    run_id = str(uuid4())
    for limit in (0, -1, 501, "all", None):
        with pytest.raises(ParseError):
            parse(ListUnitsRequest, {"run_id": run_id, "limit": limit}, None, None)
    assert parse(ListUnitsRequest, {"run_id": run_id}, None, None).limit == 100


@pytest.mark.asyncio
async def test_repeated_tick_reads_its_saved_decision_before_any_new_work():
    run = RunInput(uuid4(), uuid4(), "sample", "")
    tick_id = uuid4()
    ledger = AsyncMock(spec=RunLedgerPort)
    ledger.tick_reply.return_value = AppliedWork((), (), None, None, False, True)
    scheduler, clock = Mock(), Mock()
    reply = await Tick(ledger, scheduler, "local", clock).run(TickInput(run, tick_id, ()))
    assert not reply.start and not reply.cancel
    ledger.tick_reply.assert_awaited_once_with(LaunchScope(run.tenant, run.application), tick_id)
    assert len(ledger.mock_calls) == 1
    assert not scheduler.mock_calls and not clock.mock_calls


@pytest.mark.asyncio
async def test_edit_replay_reopens_one_committed_request_before_waking():
    """The person themself (an agent is refused at the edge: the spec `needs` `self`, U23)."""
    actor, tenant, run = uuid4(), uuid4(), uuid4()
    call = CallContext(tenant, "local", actor, (Actor(actor, "person"),), {}, "retry", "api", None)
    request = EditRequest(uuid4(), uuid4(), "eA==")
    rows, custody, wake = AsyncMock(), AsyncMock(), AsyncMock()
    persisted = {"state": "edited", "run_id": str(run), "wake_scope": ""}
    rows.inspect_output_edit.return_value = persisted
    refusals = RefusalFactory(release_registries())
    result = await OutputEdits(rows, custody, wake, refusals).confirm(call, request)
    assert not custody.mock_calls
    rows.confirm_output_edit.assert_not_awaited()
    assert result.receipt == {"state": "edited", "run_id": str(run)}
    args = rows.inspect_output_edit.await_args.args
    assert (args[0].tenant, args[0].application) == (tenant, "local")
    assert args[1:4] == (request.request_ref, actor, request.displayed_revision)
    wake.assert_awaited_once_with("local", run, "")
    entry = next(
        entry for entry in make_snapshot().entries.values() if entry.name == "control_edit_output"
    )
    assert entry.person_only and set(entry.principals) == {"person"} and entry.mode == "act"
    assert set(entry.surfaces) == {"api"}


def test_takeover_inspection_is_person_only():
    """Defect: An agent can read a workspace transfer and capability epoch (SD-52)."""
    entry = next(
        entry for entry in make_snapshot().entries.values() if entry.name == "control_takeover_show"
    )
    assert entry.mode == "read"
    assert entry.person_only and set(entry.principals) == {"person"}


def test_tick_and_edit_decision_writes_use_one_database_call_each():
    # The application can read custody or signal the scheduler outside a decision. The two
    # PostgreSQL methods that open these decisions may await only their generated DB wrapper.
    paths = {
        "postgres_session_recorder.py": ("confirm_output_edit", {"functions.confirm_output_edit"}),
        "postgres_run_ledger.py": ("apply_decisions", {"_guarded", "functions.apply_decisions"}),
    }
    for filename, (method, expected) in paths.items():
        tree = ast.parse(
            (ROOT / "src/mission_control/adapters/postgres" / filename).read_text(encoding="utf-8")
        )
        fn = next(
            n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef) and n.name == method
        )
        waits = [n for n in ast.walk(fn) if isinstance(n, ast.Await)]
        assert len(waits) == 1
        calls = {
            ast.unparse(n.func)
            for n in ast.walk(waits[0])
            if isinstance(n, ast.Call)
            and ast.unparse(n.func) not in {"_scope", "cast", "encode_value"}
        }
        assert calls == expected
    for filename in ("tick.py", "output_edits.py"):
        tree = ast.parse((ROOT / APP / "engine" / filename).read_text(encoding="utf-8"))
        assert not any(isinstance(n, (ast.With, ast.AsyncWith)) for n in ast.walk(tree))
        assert not any(
            isinstance(n, ast.Attribute) and n.attr in {"transaction", "acquire", "release"}
            for n in ast.walk(tree)
        )
    assert "limit" in signature(RunLedgerPort.run_units).parameters
    assert (
        signature(RunLedgerPort.run_units).parameters["limit"].default
        is signature(RunLedgerPort.run_units).empty
    )
