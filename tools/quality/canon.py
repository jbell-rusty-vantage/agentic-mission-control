"""The Canon enforcer: `canon.source`, then `canon.name` (00, 7.1, A1 and A2; 02, 7.3).

    ./dev check canon [--root <path>] [--base <commit>] [--step <n>]

`canon.source` holds `canon/` to its record, `canon/SOURCE.toml` (`tools/canon/source.py`).
`canon.name` holds the names code declares to the canon's families (`tools/canon/names.py`). It
prints the lines of both in 02's form, notes on stderr, and exits 2 when either rule could not
run, otherwise 1 when either failed, otherwise 0. Neither needs the stack, the network or the
research workspace.

It takes 7.3's arguments from `_enforcer.parse_arguments`, as every enforcer does, and runs its
rules itself rather than through `_enforcer.run_enforcer`: where 5.2 and A1 exit 2, the line they
print is a line of the rule, on stdout and beside the other rule's lines, which the stderr message
of `EnforcerError` cannot carry.

The paths `canon.name` does not read are the waiting list's (A1 step 2). This file reads the list
with the Waiting enforcer's own reader, `waiting.parse_list` (02's 5.16), and gives the rule the
`path` of each entry, so that `tools/canon/` imports nothing of `tools/quality/`.

`canon.name` reads the canon's YAML, so it needs PyYAML, which the standard library lacks: run
under an interpreter without it (as `./dev check` runs every enforcer), this file runs itself
again in the repository's environment (`uv run --no-sync`), as `contract` runs its check there,
once: the run again carries the marker IN_ENVIRONMENT, and without PyYAML there too it stops.
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path

from _enforcer import EnforcerError, parse_arguments
from waiting import LIST as WAITING_LIST
from waiting import parse_list

REPOSITORY = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPOSITORY / "tools" / "canon"))

from names import CanonUnreadable, read_file  # noqa: E402 (tools/canon is not a package)

ENFORCER = "canon"
RULES = ("source", "name")
# Set on the run again under `uv run`, so that a second run without PyYAML stops, not spawns.
IN_ENVIRONMENT = "DEV_CANON_IN_ENVIRONMENT"


def run_in_environment(argv: list[str]) -> int:
    """This file again, under the repository's environment, which holds PyYAML; once."""
    if os.environ.get(IN_ENVIRONMENT):
        print(f"{ENFORCER}: could not run: PyYAML is missing in the repository's environment too: "
              "./dev setup", file=sys.stderr)  # fmt: skip
        return 2
    uv = shutil.which("uv")
    if uv is None:
        print(f"{ENFORCER}: could not run: PyYAML is missing and uv is not on PATH: ./dev setup",
              file=sys.stderr)  # fmt: skip
        return 2
    command = [uv, "run", "--no-sync", "--project", str(REPOSITORY), "python", "-X", "utf8",
               str(Path(__file__).resolve()), *argv]  # fmt: skip
    env = {**os.environ, IN_ENVIRONMENT: "1"}
    return subprocess.run(command, env=env, check=False).returncode


def read_waiting(root: Path) -> frozenset[str]:
    """The `path` of every entry of the root's waiting list, read by `waiting.parse_list`; a
    missing list is an empty one. Raises CanonUnreadable, `canon.name: <list>: <what>`, where that
    reader refuses the list."""
    if not (root / WAITING_LIST).is_file():
        return frozenset()
    text = read_file(root, WAITING_LIST, "canon.name")
    try:
        entries = parse_list(text, WAITING_LIST)
    except EnforcerError as error:
        what = str(error).removeprefix(WAITING_LIST).removeprefix(":").strip()
        raise CanonUnreadable(f"canon.name: {WAITING_LIST}: {what}") from error
    return frozenset(entry.path for entry in entries)


def main(argv: list[str]) -> int:
    context = parse_arguments(ENFORCER, RULES, argv)
    if isinstance(context, int):
        return context
    if importlib.util.find_spec("yaml") is None:
        return run_in_environment(argv)
    from names import name_rule
    from source import check_source

    lines: list[str] = []
    could_not_run = False
    try:
        lines += [violation.text() for violation in check_source(context.root)]
    except CanonUnreadable as error:
        lines.append(str(error))
        could_not_run = True
    try:
        violations, notes = name_rule(context.root, read_waiting(context.root))
        lines += [violation.text() for violation in violations]
        for note in notes:
            print(note, file=sys.stderr)
    except CanonUnreadable as error:
        lines.append(str(error))
        could_not_run = True
    for text in lines:
        print(text)
    return 2 if could_not_run else 1 if lines else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
