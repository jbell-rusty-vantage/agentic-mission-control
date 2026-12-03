"""The Lint enforcer: ruff, with the rule set of `pyproject.toml` (02, 5.15, 7.3; FV-D135 EM-37,
the rank "lint").

    ./dev check lint [--root <path>]

- `ruff`: `ruff check` or `ruff format --check` fails on a Python file off the waiting list (and
  outside the planted violations), with the root's `pyproject.toml`. ruff is the one pinned in
  `uv.lock`, run in the repository's environment, in the root.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Iterator

from _enforcer import Context, EnforcerError, Violation, run_enforcer
from _tree import Tree, in_chunks, run_tool

ENFORCER = "lint"
RULES = ("ruff",)
# `ruff check --output-format concise`: `<path>:<line>:<column>: <code> <message>`.
CHECK_LINE = re.compile(r"^(?P<path>.+?):(?P<line>[0-9]+):[0-9]+: (?P<what>.+)$")
FORMAT_LINE = re.compile(r"^Would reformat: (?P<path>.+)$")


def relative(path: str) -> str:
    return path.strip().replace("\\", "/").removeprefix("./")


def run_ruff(tree: Tree, args: list[str], files: list[str], form: re.Pattern[str]) -> list[str]:
    """ruff's lines of `form`. An exit of 1 with no such line is a ruff this rule cannot read:
    EnforcerError (exit 2), never a pass."""
    lines: list[str] = []
    for chunk in in_chunks(files):
        done = run_tool("ruff", [*args, *chunk], tree.root)
        if done.returncode not in (0, 1):
            raise EnforcerError(f"ruff {args[0]} exited {done.returncode}: {done.stderr.strip()}")
        found = [text for text in done.stdout.splitlines() if form.match(text)]
        if done.returncode == 1 and not found:
            said = (done.stdout + done.stderr).strip().splitlines()
            raise EnforcerError(f"ruff {args[0]} exited 1 with no line read: {said[-1:]}")
        lines += found
    return lines


def find_violations(context: Context) -> Iterator[Violation]:
    tree = Tree(context)
    files = tree.files(suffix=".py")
    if not files:
        return
    check = ["check", "--no-fix", "--output-format", "concise", "--quiet", "--force-exclude"]
    for text in run_ruff(tree, check, files, CHECK_LINE):
        if match := CHECK_LINE.match(text):
            yield Violation(
                "ruff", relative(match["path"]), match["what"].strip(), int(match["line"])
            )
    for text in run_ruff(tree, ["format", "--check", "--force-exclude"], files, FORMAT_LINE):
        if match := FORMAT_LINE.match(text):
            yield Violation("ruff", relative(match["path"]), "ruff format --check fails")


if __name__ == "__main__":
    sys.exit(run_enforcer(ENFORCER, RULES, find_violations))
