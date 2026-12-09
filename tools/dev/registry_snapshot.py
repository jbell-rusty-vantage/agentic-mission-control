"""The registry's snapshot, written to a file (01, 7.3 and 7.6; 02, 7.4): run by `./dev docs` in the
repository's environment, as `python registry_snapshot.py <target> [--check]`.

The snapshot is the one the API process serves: `bootstrap/api_process.compose_registry` over the
same operation declarations, at the tree's `RELEASE` unless a cut names its own. No handler is
called: the snapshot is made from the entries' facts alone. It is written as RFC 8785 canonical
JSON.
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any, Never

from mission_control.application.authoring.authoring_operations import (
    check_entry,
    compose_entry,
    validate_entry,
)
from mission_control.application.authoring.fit import fit_operation
from mission_control.application.catalog.catalog_operations import catalog_entries
from mission_control.application.engine.fork_groups import group_operations
from mission_control.application.engine.fork_plans import ForkPlans
from mission_control.application.engine.output_edits import edit_operation
from mission_control.application.engine.run_reads import run_read_entries
from mission_control.application.engine.steering import command_entries
from mission_control.application.engine.task_rounds import packet_operation, review_operation
from mission_control.application.launch.launch_operations import launch_entries
from mission_control.application.people.page_acts import person_operations
from mission_control.application.people.secret_operations import (
    SECRET_OPERATIONS,
    secret_entries,
)
from mission_control.application.people.takeover import takeover_entries
from mission_control.application.record.entry_reads import entry_read_entries
from mission_control.application.record.record_stream import record_operations
from mission_control.bootstrap.api_process import compose_registry
from mission_control.domain.engine.compiler import release_registries
from mission_control.domain.surface.edge_types import CallContext, RegistrySnapshot
from mission_control.domain.surface.operation_registry import canonical_json, snapshot_json
from mission_control.release import RELEASE


def no_sources() -> Never:
    raise RuntimeError("a snapshot is made from the entries' facts; show_status is never called")


async def unbound(call: CallContext, request: object) -> Never:
    raise RuntimeError("a snapshot is made from the entries' facts; no call is dispatched")


def make_snapshot(release: str = RELEASE) -> RegistrySnapshot:
    ports: Any = None  # Entry factories capture services; snapshot generation never dispatches.
    entries = (
        validate_entry(),
        check_entry(unbound),
        compose_entry(unbound),
        fit_operation(unbound),
        *launch_entries(unbound),
        *command_entries(unbound, unbound, unbound, unbound, unbound),
        *person_operations(ports),
        *record_operations(ports),
        ForkPlans(ports, ports).operation(),
        *group_operations(ports, ports, ports, unbound),
        packet_operation(unbound, release_registries()),
        review_operation(unbound, unbound),
        *takeover_entries(unbound, unbound, unbound),
        edit_operation(unbound),
        *catalog_entries(unbound),
        *secret_entries(dict.fromkeys(SECRET_OPERATIONS, unbound)),
        *run_read_entries(unbound),
        *entry_read_entries(unbound, unbound, unbound, unbound, unbound, unbound),
    )
    return compose_registry(no_sources, entries, release_registries(), release)[1]


def render_snapshot(release: str = RELEASE) -> bytes:
    return canonical_json(snapshot_json(make_snapshot(release))) + b"\n"


def write_snapshot(target: Path, release: str = RELEASE) -> None:
    """The registry's snapshot at `release`, written to `target`."""
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(render_snapshot(release))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.check:
        if not args.target.exists() or args.target.read_bytes() != render_snapshot():
            parser.exit(1, "CLI registry is stale; run ./dev docs\n")
    else:
        write_snapshot(args.target)
