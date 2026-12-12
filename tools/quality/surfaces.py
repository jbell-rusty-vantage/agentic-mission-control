"""The Surfaces enforcer: one snapshot gives surfaces that agree, a tool list under its ceilings,
and reads that stay compatible (02, 7.3, 9.6; 01, 7.3 and 7.4; R-02-24).

    ./dev check surfaces [--root <path>]

It reads the registry's snapshot, `.generated/registry.json` of the root, which `./dev docs
--snapshot` writes (01's `snapshot_from_json`, its hash taken again).

- `parity`: `check_parity`, the Surface generator's: the surfaces made from the snapshot disagree
  with its entries (an entry missing from a surface it names, or on one it does not; a tool's or a
  command's fields that are not the request's).
- `ceilings`: `check_ceilings` with the stand-in counter `approximate_tokens` finds an agent tool
  profile's list (the snapshot's `profiles`) past a ceiling: 30 tools, 6,000 tokens (U18).
- `reads`: against each earlier snapshot `releases/<release>/registry.json`, `reads_compatible`
  finds a read that lost compatibility.

It imports Mission Control's domain, so it runs in the repository's environment.
"""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from _enforcer import Context, EnforcerError, Violation, run_enforcer

ENFORCER = "surfaces"
RULES = ("parity", "ceilings", "reads")
SNAPSHOT = ".generated/registry.json"
RELEASES = "releases"
LOST_FIELD = re.compile(r"^reply\.(?P<field>\S+) removed$")


def read_snapshot(root: Path, path: str) -> Any:
    from mission_control.domain.surface.snapshot_file import snapshot_from_json

    file = root / path
    if not file.is_file():
        raise EnforcerError(f"{path} is missing: ./dev docs --snapshot writes it")
    try:
        return snapshot_from_json(json.loads(file.read_text(encoding="utf-8")))
    except (json.JSONDecodeError, ValueError) as error:
        raise EnforcerError(f"{path}: {error}") from error


def find_parity(snapshot: Any) -> Iterator[Violation]:
    from mission_control.domain.surface.surface_generator import check_parity

    for what in check_parity(snapshot):
        yield Violation("parity", SNAPSHOT, what)


def find_ceilings(snapshot: Any) -> Iterator[Violation]:
    from mission_control.domain.surface.surface_generator import approximate_tokens, check_ceilings

    for finding in check_ceilings(snapshot, approximate_tokens):
        what = (
            f"profile {finding.profile}: {finding.code}: {finding.measured} "
            f"against the ceiling {finding.limit}"
        )
        yield Violation("ceilings", SNAPSHOT, what)


def find_reads(root: Path, snapshot: Any, where: str, own: str | None) -> Iterator[Violation]:
    from mission_control.domain.surface.compatibility import reads_compatible

    folder = root / RELEASES
    earlier = sorted(folder.glob("*/registry.json")) if folder.is_dir() else []
    for file in earlier:
        release = file.parent.name
        if release == own:
            continue
        old = read_snapshot(root, file.relative_to(root).as_posix())
        for found in reads_compatible(old, snapshot):
            name, _, rest = found.partition(": ")
            lost = LOST_FIELD.match(rest)
            what = f"the reply lost the field {lost['field']}" if lost else rest
            yield Violation("reads", where, f"{name}: {what} since {release}")


def check_snapshot(root: Path, where: str, own: str | None = None) -> Iterator[Violation]:
    """The three rules on the snapshot at `where`, against every release under `releases/` but
    `own`: `./dev check surfaces` on `.generated/registry.json`, and `./dev cut release` on the
    snapshot of the release it cuts (9.6, step 4)."""
    snapshot = read_snapshot(root, where)
    for violation in [*find_parity(snapshot), *find_ceilings(snapshot)]:
        yield Violation(violation.rule, where, violation.message, violation.line)
    yield from find_reads(root, snapshot, where, own)


def find_violations(context: Context) -> Iterator[Violation]:
    yield from check_snapshot(context.root, SNAPSHOT)


if __name__ == "__main__":
    sys.exit(run_enforcer(ENFORCER, RULES, find_violations, needs="mission_control"))
