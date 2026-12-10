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

A rule that `tools/quality/notices.toml` of the root being checked lists is a notice (startup mode,
John, 2026-12-10; docs/CHECKS.md): its lines are printed on stderr after `notice: ` and do not make
the exit 1. The file is read from the root, so a planted tree, which has none, fires as before. A
listed rule that no enforcer has, or a file that does not parse, is exit 2: a typo loosens nothing.
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tomllib
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date
from pathlib import Path

FOLDER = Path(__file__).resolve().parent
# The enforcers whose rules need the stack: their walks are in 02's acceptance file, and neither
# `./dev check` nor the runner of the planted violations runs them (7.3, the column "Needs").
NEEDS_THE_STACK = frozenset({"contract"})
# The rules that report without failing, read from the root being checked (docs/CHECKS.md).
NOTICES = "tools/quality/notices.toml"
NOTICE_KEYS = frozenset({"rule", "why", "since"})
_RULE_NAME = re.compile(r"^([a-z_]+)\.([a-z_]+)$")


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
    """Run one enforcer: parse the arguments of 7.3, print each violation (a notice's on stderr,
    `print_violations`), return the exit code. With `needs`, a module the standard library lacks,
    it runs again in the repository's environment when this interpreter lacks that module
    (`run_in_environment`)."""
    context = parse_arguments(enforcer, rules, argv)
    if isinstance(context, int):
        return context
    if needs is not None and importlib.util.find_spec(needs) is None:
        return run_in_environment(enforcer, sys.argv[1:] if argv is None else argv, needs)
    try:
        notices = read_notices(context.root, enforcer, rules)
        violations = list(find_violations(context))
    except EnforcerError as error:
        # Section 5, "A file that cannot be read": `<enforcer>: <path>: <what is wrong>`.
        print(f"{enforcer}: {error}", file=sys.stderr)
        return 2
    lines = [(f"{enforcer}.{v.rule}", v.render(enforcer)) for v in violations]
    return 1 if print_violations(lines, notices) else 0


@dataclass(frozen=True)
class Notice:
    """One entry of `tools/quality/notices.toml`: a rule that reports without failing."""

    rule: str  # `<enforcer>.<rule>`
    why: str
    since: str  # YYYY-MM-DD


def read_notices(root: Path, enforcer: str, rules: tuple[str, ...]) -> dict[str, Notice]:
    """The entries of the root's `tools/quality/notices.toml` that name a rule of `enforcer`, by
    `<enforcer>.<rule>`; none when the root has no such file (a planted tree). Every entry is
    checked, whichever enforcer it names. Raises EnforcerError (exit 2) when the file does not
    parse, an entry lacks a key or holds another, names an enforcer that does not exist or a rule
    `enforcer` does not have, or repeats a rule."""
    file = root / NOTICES
    if not file.is_file():
        return {}
    try:
        data = tomllib.loads(file.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        raise EnforcerError(f"{NOTICES}: does not parse: {error}") from error
    rows = data.get("notice", [])
    if set(data) - {"notice"} or not isinstance(rows, list):
        raise EnforcerError(f"{NOTICES}: holds something other than [[notice]] entries")
    known = set(list_enforcers()) | NEEDS_THE_STACK
    found: dict[str, Notice] = {}
    for number, row in enumerate(rows, start=1):
        notice = read_notice(row, number, known)
        if notice.rule in found:
            raise EnforcerError(f"{NOTICES}: entry {number}: {notice.rule} is listed twice")
        found[notice.rule] = notice
    for name in found:
        owner, rule = name.split(".")
        if owner == enforcer and rule not in rules:
            raise EnforcerError(
                f"{NOTICES}: {name} is not a rule of {enforcer}, whose rules are {', '.join(rules)}"
            )
    return {name: notice for name, notice in found.items() if name.split(".")[0] == enforcer}


def read_notice(row: object, number: int, known: set[str]) -> Notice:
    """One entry of the notices file, checked; EnforcerError where it breaks the file's shape."""
    where = f"{NOTICES}: entry {number}"
    if not isinstance(row, dict) or set(row) != NOTICE_KEYS:
        raise EnforcerError(f"{where}: must have exactly the keys rule, why and since")
    rule, why, since = row["rule"], row["why"], row["since"]
    match = _RULE_NAME.match(rule) if isinstance(rule, str) else None
    if match is None:
        raise EnforcerError(f"{where}: rule {rule!r} is not <enforcer>.<rule>")
    if match.group(1) not in known:
        raise EnforcerError(f"{where}: {rule} names no enforcer of tools/quality/")
    if not isinstance(why, str) or not why.strip():
        raise EnforcerError(f"{where}: {rule} has no why")
    if isinstance(since, date):
        since = since.isoformat()
    if not isinstance(since, str) or not is_iso_day(since):
        raise EnforcerError(f"{where}: since {since!r} is not a date YYYY-MM-DD")
    return Notice(rule=rule, why=why, since=since)


def is_iso_day(value: str) -> bool:
    """True for a date written YYYY-MM-DD."""
    try:
        return len(value) == 10 and date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def print_violations(lines: list[tuple[str, str]], notices: dict[str, Notice]) -> bool:
    """Print each violation's line, given as (`<enforcer>.<rule>`, line): on stdout, or on stderr
    after `notice: ` when its rule is a notice, with one closing line for each such rule. True
    when any line is a failure, which makes the exit 1."""
    failed = False
    reported: dict[str, int] = {}
    for rule, text in lines:
        if rule in notices:
            print(f"notice: {text}", file=sys.stderr)
            reported[rule] = reported.get(rule, 0) + 1
        else:
            print(text)
            failed = True
    for rule, count in reported.items():
        since = notices[rule].since
        print(f"notice: {rule}: {count} line(s) reported, not refused ({NOTICES}, since {since})",
              file=sys.stderr)  # fmt: skip
    return failed
