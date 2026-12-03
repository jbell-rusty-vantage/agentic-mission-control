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
An enforcer is run by `enforcer_command`, through `_launch.py`: two of them are named as modules of
the standard library are (`types`, `secrets`), and no script of this folder may put the folder
first on `sys.path`. Who imports from this folder appends it to `sys.path`; never inserts it.
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import shutil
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

    def choose_base(self) -> str:
        """The base of 7.3, the one place it is chosen: `--base`; at a gate, the tag of the step
        before, which the clone must hold; else HEAD (in the hook, the staged files against it)."""
        if self.base is not None:
            return self.base
        if self.step is not None:
            tag = f"step-{self.step - 1}"
            if not self.run_git("tag", "--list", tag).strip():
                raise EnforcerError(
                    f"the gate of step {self.step} compares with the tag {tag}, which this "
                    f"clone lacks: the gate of step {self.step - 1} makes it, or "
                    f"`git fetch origin tag {tag}`"
                )
            return tag
        return "HEAD"

    def read_at(self, base: str, path: str) -> str | None:
        """A file's text at the base, or None when the base lacks it; the base must be a commit."""
        self.run_git("rev-parse", "--verify", "--quiet", f"{base}^{{commit}}")
        if not self.run_git("ls-tree", "--name-only", base, "--", path).strip():
            return None
        return self.run_git("show", f"{base}:{path}")


# An enforcer's rules, as one function from a run's context to the violations it finds.
ViolationFinder = Callable[[Context], Iterable[Violation]]


def enforcer_command(name: str, *arguments: str, python: str = sys.executable) -> list[str]:
    """The command that runs one enforcer: `python -X utf8 -P _launch.py <name> <arguments>`."""
    return [python, "-X", "utf8", "-P", str(FOLDER / "_launch.py"), name, *arguments]


def run_in_environment(enforcer: str, argv: list[str], needs: str) -> int:
    """The enforcer again, under the repository's environment (`uv run --no-sync`), for one whose
    rules import what the standard library lacks (`needs`, a module). Once: the run again carries
    the marker DEV_ENFORCER_IN_ENVIRONMENT, and lacking the module there too it exits 2."""
    marker = "DEV_ENFORCER_IN_ENVIRONMENT"
    if os.environ.get(marker):
        print(f"{enforcer}: {needs} is missing in the repository's environment too: ./dev setup",
              file=sys.stderr)  # fmt: skip
        return 2
    uv = shutil.which("uv")
    if uv is None:
        print(f"{enforcer}: it needs {needs}, and uv is not on PATH: ./dev setup",
              file=sys.stderr)  # fmt: skip
        return 2
    command = [uv, "run", "--no-sync", "--project", str(FOLDER.parents[1]), "python",
               *enforcer_command(enforcer, *argv, python="python")[1:]]  # fmt: skip
    return subprocess.run(command, env={**os.environ, marker: "1"}, check=False).returncode


def list_enforcers() -> list[str]:
    """The enforcers that need nothing: each `.py` file of `tools/quality/` whose name does not
    start with `_`, but those of NEEDS_THE_STACK."""
    return sorted(
        path.stem
        for path in FOLDER.glob("*.py")
        if not path.name.startswith("_") and path.stem not in NEEDS_THE_STACK
    )


def parse_arguments(
    enforcer: str,
    rules: tuple[str, ...],
    argv: list[str] | None,
    own: Callable[[argparse.ArgumentParser], None] | None = None,
    taken: dict[str, object] | None = None,
) -> Context | int:
    """The arguments of 7.3, the one parser of every enforcer: the run's context, or the exit code
    of a run that ends here (0 once `--rules` has printed the rule names, one a line; 2 when the
    root is not a folder, said on stderr). An enforcer that takes arguments of its own beside 7.3's
    (`commits`: 7.4's range and `--message-file`) adds them with `own`, and finds their values in
    `taken`."""
    parser = argparse.ArgumentParser(prog=f"./dev check {enforcer}")
    if own is not None:
        own(parser)
    parser.add_argument(
        "--root", type=Path, default=FOLDER.parents[1], help="the tree to read (the repository)"
    )
    parser.add_argument("--base", help="the commit a rule that compares two states compares with")
    parser.add_argument("--step", type=int, help="the step of a gate, for the rules that need one")
    parser.add_argument("--rules", action="store_true", help="print the rule names, one a line")
    args = parser.parse_args(argv)
    if taken is not None:
        taken.update(vars(args))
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
    needs: str | None = None,
) -> int:
    """Run one enforcer: parse the arguments of 7.3, print each violation, return the exit code.
    With `needs`, a module the standard library lacks, it runs again in the repository's
    environment when this interpreter lacks that module (`run_in_environment`)."""
    context = parse_arguments(enforcer, rules, argv)
    if isinstance(context, int):
        return context
    if needs is not None and importlib.util.find_spec(needs) is None:
        return run_in_environment(enforcer, sys.argv[1:] if argv is None else argv, needs)
    try:
        violations = list(find_violations(context))
    except EnforcerError as error:
        # Section 5, "A file that cannot be read": `<enforcer>: <path>: <what is wrong>`.
        print(f"{enforcer}: {error}", file=sys.stderr)
        return 2
    for violation in violations:
        print(violation.render(enforcer))
    return 1 if violations else 0
