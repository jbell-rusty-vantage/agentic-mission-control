"""`./dev check`: every rule that needs nothing, and their planted violations (02, 7.4).

    ./dev check [<enforcer>] [--root <path>] [--base <commit>] [--step <n>] [--report <file>]

With no enforcer named it runs every enforcer of `tools/quality/` on the root, then the runner of
this repository's planted violations (`tests/enforcers/test_enforcers_fire.py`), every table of
cases (`tests/tables/**/test_*_table.py`) and every file of `tests/checks/`, as far as they exist.
`--root` is the tree the enforcers read; the tests are always this repository's. It takes no network
and no stack. It prints one line for each violation and nothing when all pass; it exits 0, 1 with
any violation or failed test, and 2 when something could not run. `--report` also writes the
outcome of each part as JSON.

It refuses to run in a clone whose `pre-commit` and `commit-msg` hooks are not installed, unless the
variable `CI` is set: `./dev setup` installs them (R-02-37).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

from dev_setup import find_missing_hooks
from toolchain import UV_MISSING, find_uv

ROOT = Path(__file__).resolve().parents[2]
ENFORCERS = ROOT / "tools" / "quality"
RUNNER = "tests/enforcers/test_enforcers_fire.py"
NAVIGATION_INPUTS = (
    "tools/search",
    "tools/canon",
    "tools/dev",
    "tools/quality/documents.py",
    "docs",
    "features",
    "README.md",
    ":(glob)**/AGENTS.md",
    ".sdlc/modules.json",
    "canon",
    "tests/acceptance/test_*.py",
    "tests/checks/test_search*.py",
)
SEARCH_CHECK = "tests/checks/test_search_cases.py"
# The repository variables Git exports to a hook; the test run gets none of them (run_tests).
GIT_REPOSITORY_VARIABLES = frozenset(
    {"GIT_DIR", "GIT_INDEX_FILE", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY"}
)

sys.path.append(str(ENFORCERS))  # after the standard library: see tools/quality/_launch.py
from _enforcer import (  # noqa: E402 (the enforcers' folder is not a package)
    NEEDS_THE_STACK,
    Context,
    EnforcerError,
    enforcer_command,
    list_enforcers,
)


@dataclass
class Outcome:
    part: str
    exit: int
    lines: list[str] = field(default_factory=list)


def run_one_enforcer(
    name: str, root: Path, base: str | None, step: int | None, extra: list[str]
) -> Outcome:
    command = enforcer_command(name, "--root", str(root))
    if base is not None:
        command += ["--base", base]
    if step is not None:
        command += ["--step", str(step)]
    command += extra
    done = subprocess.run(
        command, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False
    )
    if done.stderr:
        sys.stderr.write(done.stderr)
    return Outcome(name, done.returncode, done.stdout.splitlines())


def find_test_files(base: str | None = "HEAD") -> list[str]:
    """The runner, the tables and the checks; the search's check only when a navigation source
    differs from the base (7.4), or when the base cannot be chosen. It is left out, not collected
    and skipped: A8's search 3 counts a skipped test as a hit."""
    found = [RUNNER] if (ROOT / RUNNER).is_file() else []
    for pattern in ("tests/tables/**/test_*_table.py", "tests/checks/test_*.py"):
        found += sorted(p.relative_to(ROOT).as_posix() for p in ROOT.glob(pattern))
    if SEARCH_CHECK in found and base is not None and not find_search_changes(base):
        found.remove(SEARCH_CHECK)
    return found


def find_search_changes(base: str) -> list[str]:
    """The navigation sources that differ from the base, or are new and not yet added."""
    changed: set[str] = set()
    commands = (
        ["diff", "--name-only", base, "--", *NAVIGATION_INPUTS],
        ["ls-files", "--others", "--exclude-standard", "--", *NAVIGATION_INPUTS],
    )
    for args in commands:
        done = subprocess.run(
            ["git", "-C", str(ROOT), *args], capture_output=True, text=True, check=False
        )
        changed |= {line for line in done.stdout.splitlines() if "__pycache__" not in line}
    return sorted(changed)


def find_base(base: str | None, step: int | None) -> str | None:
    """The base of 7.3, as every enforcer chooses it (`Context.choose_base`); None when it cannot
    be chosen, which the enforcers report themselves."""
    try:
        return Context(root=ROOT, base=base, step=step).choose_base()
    except EnforcerError:
        return None


def run_tests(files: list[str]) -> Outcome:
    """The runner, the tables and the checks, in one pytest run; their output only on a failure."""
    uv = find_uv()
    if uv is None:
        return Outcome("tests", 2, [f"dev: {UV_MISSING}"])
    # Inside a hook Git exports the repository being committed (always in a linked worktree): a test
    # that runs `git -C <its own tree>` with these would write that repository's index instead.
    environment = {k: v for k, v in os.environ.items() if k not in GIT_REPOSITORY_VARIABLES}
    done = subprocess.run(
        [uv, "run", "--no-sync", "pytest", "-q", "-p", "no:cacheprovider", *files],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if done.returncode == 0:
        return Outcome("tests", 0)
    # pytest: 1 is a failed test; any other code is a run that could not be made.
    lines = (done.stdout + done.stderr).splitlines()
    return Outcome("tests", 1 if done.returncode == 1 else 2, lines)


def run_check(
    enforcer: str | None,
    root: Path,
    base: str | None,
    step: int | None,
    report: Path | None,
    passed_on: list[str] | None = None,
) -> int:
    """`passed_on` is what `./dev check commits` takes beside 7.3's arguments, passed on to the
    enforcer: a range of commits, or `--message-file <file>` (the `commit-msg` hook)."""
    passed_on = passed_on or []
    if passed_on and enforcer != "commits":
        print(
            "dev: a range or --message-file is the commits enforcer's alone\n"
            "  fix: ./dev check commits <range>",
            file=sys.stderr,
        )
        return 2
    missing = find_missing_hooks()
    if missing:
        print(
            f"dev: the Git hooks {', '.join(missing)} are not installed in this clone, so a commit "
            "would not run `./dev check`\n  fix: ./dev setup",
            file=sys.stderr,
        )
        return 2
    known = list_enforcers()
    if enforcer is not None and enforcer not in known and enforcer not in NEEDS_THE_STACK:
        print(
            f"dev: there is no enforcer {enforcer!r}\n  fix: name one of {', '.join(known)}",
            file=sys.stderr,
        )
        return 2
    names = [enforcer] if enforcer else known
    outcomes = [run_one_enforcer(name, root, base, step, passed_on) for name in names]
    if enforcer is None:
        outcomes.append(run_tests(find_test_files(find_base(base, step))))
    for outcome in outcomes:
        for line in outcome.lines:
            print(line)
    code = max((outcome.exit for outcome in outcomes), default=0)
    code = code if code in (0, 1) else 2
    if report is not None:
        report.parent.mkdir(parents=True, exist_ok=True)
        summary = {"root": str(root), "base": base, "step": step, "exit": code}
        summary["parts"] = [asdict(o) for o in outcomes]
        report.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return code
