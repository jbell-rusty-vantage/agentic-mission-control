"""The registry's snapshot, written to a file (01, 7.3 and 7.6; 02, 7.4): run by `./dev docs` in the
repository's environment, as `python registry_snapshot.py <target> [--check]`.

The API and this tool materialize the same domain specs. Publication writes RFC 8785
canonical JSON at the requested release.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from mission_control.application.domains import DOMAINS, PROFILES
from mission_control.domain.engine.compiler import release_registries
from mission_control.domain.surface.edge_types import RegistrySnapshot
from mission_control.domain.surface.materialize import Operations, materialize
from mission_control.domain.surface.registry_json import canonical_json
from mission_control.domain.surface.snapshot_file import snapshot_json
from mission_control.release import RELEASE

ROOT = Path(__file__).resolve().parents[2]


def make_operations(release: str = RELEASE) -> Operations:
    """Bind the domain specs for publication, without building services (no handler is bound),
    with the agent tool profiles the API publishes too.

    Args:
        release: Version to record in the snapshot.

    Returns:
        The operations by name, with the snapshot of their facts.
    """
    return materialize(
        DOMAINS,
        release_registries(),
        profiles=PROFILES,
        file_exists=lambda path: (ROOT / path).is_file(),
        release=release,
    )


def make_snapshot(release: str = RELEASE) -> RegistrySnapshot:
    """Publish the API's operation facts without building its services.

    Args:
        release: Version to record in the snapshot.

    Returns:
        The sealed snapshot for the requested release.
    """
    return make_operations(release).snapshot


def render_snapshot(release: str = RELEASE) -> bytes:
    """Encode the release snapshot for publication.

    Args:
        release: Version to record in the snapshot.

    Returns:
        Canonical JSON bytes followed by a newline.
    """
    return canonical_json(snapshot_json(make_snapshot(release))) + b"\n"


def write_snapshot(target: Path, release: str = RELEASE) -> None:
    """Publish a snapshot at the requested path.

    Args:
        target: Destination file, including its parent directories.
        release: Version to record in the snapshot.
    """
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
