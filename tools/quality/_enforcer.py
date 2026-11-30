"""What every enforcer of `tools/quality/` is built on (specification 02, section 7.3).

An enforcer is one file, `tools/quality/<enforcer>.py`, run as
`./dev check <enforcer> [--root <path>] [--base <commit>] [--step <n>]`. It names its rules, and for
each violation prints one line, `<enforcer>.<rule>: <path>[:<line>]: <what is wrong>`. It exits 0
with none, 1 with any, and 2 when it could not run; a data file it reads that does not parse is a
case of 2. Each rule has one planted violation under `tests/enforcers/<enforcer>/<rule>/`, which
`tests/enforcers/test_enforcers_fire.py` runs.

Standard library only, so that an enforcer runs before `uv sync`. This file is not an enforcer:
`list_enforcers` names every file of `tools/quality/` whose name does not start with `_` and whose
rules need no stack, and both `./dev check` and the runner of the planted violations read that list.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

FOLDER = Path(__file__).resolve().parent
# The enforcers whose rules need the stack: their walks are in 02's acceptance file, and neither
# `./dev check` nor the runner of the planted violations runs them (7.3, the column "Needs").
NEEDS_THE_STACK = frozenset({"contract"})


class EnforcerError(Exception):
    """The enforcer could not run. It exits 2 and prints this message on stderr."""


@dataclass(frozen=True)
class Violation:
    rule: str
    path: str
    message: str
    line: int | None = None

    def render(self, enforcer: str) -> str:
        where = self.path if self.line is None else f"{self.path}:{self.line}"
        return f"{enforcer}.{self.rule}: {where}: {self.message}"


@dataclass(frozen=True)
class Context:
    """What a run is given: the root it reads, and the base and the step of 7.3, "The base"."""

    root: Path
    base: str | None
    step: int | None

    def run_git(self, *args: str) -> str:
        done = subprocess.run(
            ["git", "-C", str(self.root), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if done.returncode != 0:
            raise EnforcerError(f"git {' '.join(args)} failed: {done.stderr.strip()}")
        return done.stdout

    def is_repository(self) -> bool:
        """True when the root is the top of a Git working tree (not a folder inside one)."""
        done = subprocess.run(
            ["git", "-C", str(self.root), "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            check=False,
        )
        if done.returncode != 0:
            return False
        return Path(done.stdout.strip()).resolve() == self.root.resolve()


# An enforcer's rules, as one function from a run's context to the violations it finds.
ViolationFinder = Callable[[Context], Iterable[Violation]]


def list_enforcers() -> list[str]:
    """The enforcers that need nothing: each `.py` file of `tools/quality/` whose name does not
    start with `_`, but those of NEEDS_THE_STACK."""
    return sorted(
        path.stem
        for path in FOLDER.glob("*.py")
        if not path.name.startswith("_") and path.stem not in NEEDS_THE_STACK
    )


def parse_arguments(enforcer: str, rules: tuple[str, ...], argv: list[str] | None) -> Context | int:
    """The arguments of 7.3, the one parser of every enforcer: the run's context, or the exit code
    of a run that ends here (0 once `--rules` has printed the rule names, one a line; 2 when the
    root is not a folder, said on stderr)."""
    parser = argparse.ArgumentParser(prog=f"./dev check {enforcer}")
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="the tree to read")
    parser.add_argument("--base", help="the commit a rule that compares two states compares with")
    parser.add_argument("--step", type=int, help="the step of a gate, for the rules that need one")
    parser.add_argument("--rules", action="store_true", help="print the rule names, one a line")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    if args.rules:
        for rule in rules:
            print(rule)
        return 0
    if not args.root.is_dir():
        print(f"{enforcer}: the root {args.root} is not a folder", file=sys.stderr)
        return 2
    return Context(root=args.root.resolve(), base=args.base, step=args.step)


def run_enforcer(
    enforcer: str,
    rules: tuple[str, ...],
    find_violations: ViolationFinder,
    argv: list[str] | None = None,
) -> int:
    """Run one enforcer: parse the arguments of 7.3, print each violation, return the exit code."""
    context = parse_arguments(enforcer, rules, argv)
    if isinstance(context, int):
        return context
    try:
        violations = list(find_violations(context))
    except EnforcerError as error:
        print(f"{enforcer}: could not run: {error}", file=sys.stderr)
        return 2
    for violation in violations:
        print(violation.render(enforcer))
    return 1 if violations else 0
