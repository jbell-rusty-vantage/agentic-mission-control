"""The Waiting enforcer: `tools/quality/waiting.toml` only shrinks (02, sections 5.16, 7.1, 7.3).

The waiting list names every path of today's code that is not yet as its specification says, each
with the step by whose gate it must be gone. Every other enforcer skips its paths. Three rules read
the list itself:

- `waiting.grown`, against the base: an entry covers a path that is not in the tree at the tag
  `step-0`; or the base lacks an entry, unless the entry narrows a folder entry that the same change
  removes, with a `step` no higher than that folder's; or an entry's `step` is above its `step` at
  the base. A base with no list grows nothing by the second and third tests. The rule reads Git, so
  it applies only where the root is the top of a Git working tree.
- `waiting.stale`: an entry names a path that does not exist.
- `waiting.due`: only with `--step <n>`, which `./dev gate <n>` passes: an entry whose `step` is n
  or less remains.

The base is HEAD unless `--base` names another commit: in the `pre-commit` hook that compares the
staged list with the last commit. A path exists when it is on disk and, in a Git working tree, in
the index, so that an untracked file is never the list's.

    ./dev check waiting [--root <path>] [--base <commit>] [--step <n>]
"""

from __future__ import annotations

import sys
import tomllib
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import PurePosixPath

from _framework import CannotRun, Context, Violation, main

ENFORCER = "waiting"
RULES = ("grown", "stale", "due")
LIST = "tools/quality/waiting.toml"
STEP_ZERO = "step-0"
KEYS = {"path", "step", "owner"}


@dataclass(frozen=True)
class Entry:
    path: str
    step: int
    owner: str

    def covers(self, path: str) -> bool:
        return path == self.path or path.startswith(self.path + "/")


def parse(text: str, where: str) -> list[Entry]:
    """The entries of a list, or CannotRun when it does not parse or breaks the shape of 5.16."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise CannotRun(f"{where} does not parse: {error}") from error
    unknown = set(data) - {"waiting"}
    if unknown:
        raise CannotRun(f"{where} holds keys other than [[waiting]]: {sorted(unknown)}")
    entries: list[Entry] = []
    seen: set[str] = set()
    for number, row in enumerate(data.get("waiting", []), start=1):
        if not isinstance(row, dict) or set(row) != KEYS:
            raise CannotRun(f"{where}: entry {number} must have exactly the keys path, step, owner")
        path, step, owner = row["path"], row["step"], row["owner"]
        if not isinstance(path, str) or not _is_relative_posix(path):
            raise CannotRun(f"{where}: entry {number}: path {path!r} is not a relative POSIX path")
        if not isinstance(step, int) or isinstance(step, bool) or step < 1:
            raise CannotRun(f"{where}: entry {number}: step {step!r} is not a step number")
        if not isinstance(owner, str) or not owner:
            raise CannotRun(f"{where}: entry {number}: owner {owner!r} is not a string")
        if path in seen:
            raise CannotRun(f"{where}: the path {path} has two entries")
        seen.add(path)
        entries.append(Entry(path, step, owner))
    return entries


def _is_relative_posix(path: str) -> bool:
    pure = PurePosixPath(path)
    return (
        bool(path)
        and "\\" not in path
        and not path.endswith("/")
        and not pure.is_absolute()
        and str(pure) == path
        and ".." not in pure.parts
    )


def read_head(context: Context) -> list[Entry]:
    file = context.root / LIST
    if not file.is_file():
        raise CannotRun(f"there is no {LIST} under {context.root}")
    return parse(file.read_text(encoding="utf-8"), LIST)


def read_base(context: Context, base: str) -> list[Entry] | None:
    """The list at the base commit, or None when the base has no list."""
    context.git("rev-parse", "--verify", "--quiet", f"{base}^{{commit}}")
    listed = context.git("ls-tree", "--name-only", base, "--", LIST).strip()
    if not listed:
        return None
    return parse(context.git("show", f"{base}:{LIST}"), f"{LIST} at {base}")


def tracked(context: Context, revision: str | None = None) -> set[str]:
    """The files of the index, or of a commit's tree."""
    if revision is None:
        output = context.git("ls-files", "-z")
    else:
        output = context.git("ls-tree", "-r", "-z", "--name-only", revision)
    return {path for path in output.split("\0") if path}


def step_zero(context: Context) -> set[str]:
    found = context.git("tag", "--list", STEP_ZERO).strip()
    if not found:
        raise CannotRun(
            f"the tag {STEP_ZERO} is not in this clone; it marks the commit before the first issue "
            "of build step 1 (02, 6.4); `git fetch origin tag step-0` once the tag is pushed"
        )
    return tracked(context, f"{STEP_ZERO}^{{commit}}")


def grown(context: Context, head: list[Entry], base: list[Entry] | None) -> Iterator[Violation]:
    at_step_zero = step_zero(context)
    index = tracked(context)
    for entry in head:
        if not any(entry.covers(path) for path in at_step_zero):
            yield Violation(
                "grown", entry.path, "on the waiting list, and not in the tree at step-0"
            )
            continue
        for path in sorted(p for p in index if entry.covers(p) and p not in at_step_zero):
            yield Violation(
                "grown",
                path,
                f"under the waiting folder {entry.path}, and not in the tree at step-0",
            )
    if base is None:
        return
    before = {entry.path: entry for entry in base}
    kept = {entry.path for entry in head}
    removed = [entry for path, entry in before.items() if path not in kept]
    for entry in head:
        earlier = before.get(entry.path)
        if earlier is not None:
            if entry.step > earlier.step:
                yield Violation(
                    "grown", entry.path, f"its step rose from {earlier.step} to {entry.step}"
                )
            continue
        folder = next((f for f in removed if f.covers(entry.path) and f.path != entry.path), None)
        if folder is None:
            yield Violation(
                "grown",
                entry.path,
                "the base lacks this entry; an entry is added only by narrowing a folder entry",
            )
        elif entry.step > folder.step:
            yield Violation(
                "grown",
                entry.path,
                f"narrows {folder.path} (step {folder.step}) with a higher step, {entry.step}",
            )


def stale(context: Context, head: list[Entry]) -> Iterator[Violation]:
    index = tracked(context) if context.is_repository() else None
    for entry in head:
        on_disk = (context.root / entry.path).exists()
        in_index = index is None or any(entry.covers(path) for path in index)
        if not (on_disk and in_index):
            yield Violation("stale", entry.path, "on the waiting list, and does not exist")


def due(step: int, head: list[Entry]) -> Iterator[Violation]:
    for entry in head:
        if entry.step <= step:
            yield Violation(
                "due",
                entry.path,
                f"waits with step {entry.step}; the gate of step {step} needs it gone",
            )


def check(context: Context) -> Iterator[Violation]:
    head = read_head(context)
    if context.is_repository():
        base = context.base or "HEAD"
        yield from grown(context, head, read_base(context, base))
    elif context.base is not None:
        raise CannotRun(
            f"--base needs a Git working tree, and {context.root} is not the top of one"
        )
    yield from stale(context, head)
    if context.step is not None:
        yield from due(context.step, head)


if __name__ == "__main__":
    sys.exit(main(ENFORCER, RULES, check))
