"""Defect: the launch build breaks a part of the owner directives it reaches."""

import ast
import json
import subprocess
import tomllib
from dataclasses import asdict
from datetime import UTC, datetime
from inspect import signature
from pathlib import Path
from typing import get_args
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from temporalio.converter import DataConverter

from mission_control.adapters.temporal.run_starter import TemporalRunStarter
from mission_control.application.authoring.hook_routes import HookRoutes
from mission_control.application.edge.request_parse import ParseError, parse
from mission_control.application.edge.request_verifier import (
    PrincipalRow,
    RequestVerifier,
    VerifiedClaims,
)
from mission_control.application.edge.scoped_principal_grants import ScopedPrincipalGrants
from mission_control.application.engine.run_reads import (
    ListUnitsRequest,
    PageSize,
    run_read_entries,
)
from mission_control.application.engine.session_activities import (
    SessionActivities,
    SessionDriveContext,
)
from mission_control.application.engine.session_collaborators import GateMailbox
from mission_control.application.launch.launch_operations import launch_entries
from mission_control.application.ports.provider_port import DriveContext
from mission_control.domain.engine.unit_wire import RunInput, UnitGate, UnitRef, UnitStart
from mission_control.domain.surface.edge_types import CallContext, Presented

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
    entries = run_read_entries(AsyncMock())
    assert {(entry.mode, entry.name) for entry in entries} == {
        ("read", "show_run"),
        ("read", "list_units"),
    }
    assert get_args(PageSize) == (25, 100, 500)
    # These read handlers must never open a decision transaction, accept a command, or do I/O
    # outside the projection port. The PostgreSQL implementation uses generated read wrappers.
    for source, functions in (
        (
            f"{APP}/engine/run_reads.py",
            {
                "show_run": {"rows.show_run", "scope_of", "operation_refusal"},
                "list_units": {"rows.list_units", "scope_of", "operation_refusal"},
            },
        ),
        (
            "src/mission_control/adapters/postgres/postgres_run_reads.py",
            {
                "show_run": {"self.run_overview"},
                "list_units": {"self.run_units", "self.run_overview", "ListUnitsReply", "len"},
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
                and not isinstance(fn.body[0], ast.Expr)
            ]
            assert len(implementations) == 1
            called = {
                ast.unparse(node.func)
                for node in ast.walk(implementations[0])
                if isinstance(node, ast.Call)
            }
            assert called == allowed, (source, name, called ^ allowed)


def test_unbuilt_service_and_remote_launch_have_no_agent_entry():
    entries = {entry.name: entry for entry in launch_entries(AsyncMock())}
    assert {entry.name for entry in entries.values() if entry.mode == "act"} == {
        "submit",
        "approve",
        "revoke_approval",
        "start",
        "revoke_principal",
    }
    assert entries["start"].principals == entries["submit"].principals == {"agent", "person"}
    assert entries["approve"].principals == {"person"}
    assert entries["approve"].surfaces == {"api"}
    assert set(asdict(entries["start"].request(uuid4()))) == {"run_id"}


def test_replaced_admission_modules_cannot_expose_unbounded_reads():
    for path in ("coordinator/coordinator_launch.py", "missions/admission.py"):
        assert not (ROOT / APP / path).exists()


@pytest.mark.asyncio
@pytest.mark.parametrize("operations", [None, ("list_units",)])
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
    context = await verifier.verify(Presented("token", "api", None, "req"), "req", "list_units")
    assert isinstance(context, CallContext)
    assert principals.by_subject.await_count == 2
    assert context.allows_operation("list_units")
    assert context.actor_chain[-1].kind == "agent" and context.subject == owner
    run_id = str(uuid4())
    for limit in (0, -1, 501, "all", None):
        with pytest.raises(ParseError):
            parse(ListUnitsRequest, {"run_id": run_id, "limit": limit}, None, None)
    assert parse(ListUnitsRequest, {"run_id": run_id}, None, None).limit == 100
