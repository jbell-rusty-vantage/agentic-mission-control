"""Render the CLI registry from the same operation declarations as the running API."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Never

from mission_control.application.authoring.authoring_operations import check_entry, validate_entry
from mission_control.application.authoring.fit import fit_operation
from mission_control.application.engine.run_reads import run_read_entries
from mission_control.application.launch.launch_operations import launch_entries
from mission_control.bootstrap.api_process import compose_registry
from mission_control.domain.engine.compiler import release_registries
from mission_control.domain.surface.edge_types import CallContext
from mission_control.domain.surface.operation_registry import canonical_json, snapshot_json


def no_sources() -> Never:
    raise RuntimeError("registry publication cannot read runtime status")


async def unbound(call: CallContext, request: object) -> Never:
    raise RuntimeError("registry publication cannot dispatch calls")


def render_snapshot() -> bytes:
    entries = (
        validate_entry(),
        check_entry(unbound),
        fit_operation(unbound),
        *launch_entries(unbound),
        *run_read_entries(unbound),
    )
    _, snapshot = compose_registry(no_sources, entries, release_registries())
    return canonical_json(snapshot_json(snapshot)) + b"\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    rendered = render_snapshot()
    if args.check:
        if not args.target.exists() or args.target.read_bytes() != rendered:
            parser.exit(1, "CLI registry is stale; run ./dev docs\n")
    else:
        args.target.write_bytes(rendered)
