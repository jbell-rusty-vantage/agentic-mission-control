"""The Waiting enforcer: `tools/quality/waiting.toml` only shrinks (02, sections 5.16, 7.1, 7.3).

The waiting list names every path of today's code that is not yet as its specification says, each
with the step by whose gate it must be gone. Every other enforcer skips its paths. Three rules read
the list itself:

- `waiting.grown`, against the base: an entry covers a path that is not in the tree at the tag
  `step-0`; or the base lacks an entry, unless the entry narrows a folder entry that the same change
  removes, with a `step` no higher than that folder's; or an entry's `step` is above its `step` at
  the base. A base with no list grows nothing by the second and third tests. The rule reads Git, so
  it applies only where the root is the top of a Git working tree.
- `waiting.stale`: an entry names a path that does not exist, or that is on disk and not tracked.
- `waiting.due`: only with `--step <n>`, which `./dev gate <n>` passes: an entry whose `step` is n
  or less remains.

The base (7.3, "The base"): the commit `--base` names; else, with `--step <n>`, the tag of the step
before, `step-<n-1>`; else HEAD, which in the `pre-commit` hook compares the staged list with the
last commit. A path exists when it is on disk and, in a Git working tree, in the index, so that an
untracked file is never the list's.

    ./dev check waiting [--root <path>] [--base <commit>] [--step <n>]
"""

from __future__ import annotations

import sys
import tomllib
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import PurePosixPath

from _enforcer import Context, EnforcerError, Violation, run_enforcer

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


def parse_list(text: str, where: str) -> list[Entry]:
    """The entries of a list; EnforcerError when it does not parse or breaks the shape of 5.16."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise EnforcerError(f"{where} does not parse: {error}") from error
    unknown = set(data) - {"waiting"}
    if unknown:
        raise EnforcerError(f"{where} holds keys other than [[waiting]]: {sorted(unknown)}")
    entries: list[Entry] = []
    seen: set[str] = set()
    for number, row in enumerate(data.get("waiting", []), start=1):
        if not isinstance(row, dict) or set(row) != KEYS:
            raise EnforcerError(
                f"{where}: entry {number} must have exactly the keys {sorted(KEYS)}"
            )
        path, step, owner = row["path"], row["step"], row["owner"]
        if not isinstance(path, str) or not is_relative_posix(path):
            raise EnforcerError(f"{where}: entry {number}: {path!r} is not a relative POSIX path")
        if not isinstance(step, int) or isinstance(step, bool) or step < 1:
            raise EnforcerError(f"{where}: entry {number}: step {step!r} is not a step number")
        if not isinstance(owner, str) or not owner:
            raise EnforcerError(f"{where}: entry {number}: owner {owner!r} is not a string")
        if path in seen:
            raise EnforcerError(f"{where}: the path {path} has two entries; keep one")
        seen.add(path)
        entries.append(Entry(path, step, owner))
    return entries


def is_relative_posix(path: str) -> bool:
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
        raise EnforcerError(
            f"there is no {LIST} under {context.root}; pass the repository's top as --root"
        )
    return parse_list(file.read_text(encoding="utf-8"), LIST)


def choose_base(context: Context) -> str:
    """The base of 7.3: `--base`; at a gate, the tag of the step before; else HEAD."""
    if context.base is not None:
        return context.base
    if context.step is not None:
        tag = f"step-{context.step - 1}"
        if not context.run_git("tag", "--list", tag).strip():
            raise EnforcerError(
                f"the gate of step {context.step} compares with the tag {tag}, which this "
                f"clone lacks: the gate of step {context.step - 1} makes it, or "
                f"`git fetch origin tag {tag}`"
            )
        return tag
    return "HEAD"


def read_base(context: Context, base: str) -> list[Entry] | None:
    """The list at the base commit, or None when the base has no list."""
    context.run_git("rev-parse", "--verify", "--quiet", f"{base}^{{commit}}")
    listed = context.run_git("ls-tree", "--name-only", base, "--", LIST).strip()
    if not listed:
        return None
    return parse_list(context.run_git("show", f"{base}:{LIST}"), f"{LIST} at {base}")


def list_tracked(context: Context, revision: str | None = None) -> set[str]:
    """The files of the index, or of a commit's tree."""
    if revision is None:
        output = context.run_git("ls-files", "-z")
    else:
        output = context.run_git("ls-tree", "-r", "-z", "--name-only", revision)
    return {path for path in output.split("\0") if path}


def read_step_zero(context: Context) -> set[str]:
    """The files of the tree at the tag step-0, the commit before step 1's first issue (6.4)."""
    if not context.run_git("tag", "--list", STEP_ZERO).strip():
        raise EnforcerError(
            f"the tag {STEP_ZERO} is not in this clone; it marks the commit before the first issue "
            "of build step 1 (02, 6.4); `git fetch origin tag step-0` once the tag is pushed"
        )
    return list_tracked(context, f"{STEP_ZERO}^{{commit}}")


def grown(context: Context, head: list[Entry], base: list[Entry] | None) -> Iterator[Violation]:
    """The rule `waiting.grown`: the list never grows against the base."""
    at_step_zero = read_step_zero(context)
    index = list_tracked(context)
    for entry in head:
        if not any(entry.covers(path) for path in at_step_zero):
            yield Violation(
                "grown",
                entry.path,
                "not in the tree at step-0, so it cannot wait: remove the entry",
            )
            continue
        for path in sorted(p for p in index if entry.covers(p) and p not in at_step_zero):
            yield Violation(
                "grown",
                path,
                f"made after step-0 under the waiting folder {entry.path}: narrow that entry first",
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
                    "grown",
                    entry.path,
                    f"its step rose from {earlier.step} to {entry.step}: a step only falls",
                )
            continue
        folder = next((f for f in removed if f.covers(entry.path) and f.path != entry.path), None)
        if folder is None:
            yield Violation(
                "grown",
                entry.path,
                "the base lacks this entry: remove it; an entry is added only by narrowing",
            )
        elif entry.step > folder.step:
            yield Violation(
                "grown",
                entry.path,
                f"narrows {folder.path} with step {entry.step}, above its {folder.step}",
            )


def stale(context: Context, head: list[Entry]) -> Iterator[Violation]:
    """The rule `waiting.stale`: every entry names a path that exists."""
    index = list_tracked(context) if context.is_repository() else None
    for entry in head:
        if not (context.root / entry.path).exists():
            yield Violation("stale", entry.path, "does not exist: remove the entry")
        elif index is not None and not any(entry.covers(path) for path in index):
            yield Violation("stale", entry.path, "is not tracked: remove the entry")


def due(step: int, head: list[Entry]) -> Iterator[Violation]:
    """The rule `waiting.due`: at the gate of step n, no entry of step n or less remains."""
    for entry in head:
        if entry.step <= step:
            yield Violation(
                "due",
                entry.path,
                f"waits with step {entry.step}; the gate of step {step} needs it gone",
            )


def find_violations(context: Context) -> Iterator[Violation]:
    head = read_head(context)
    if context.is_repository():
        base = choose_base(context)
        yield from grown(context, head, read_base(context, base))
    elif context.base is not None:
        raise EnforcerError(
            f"--base needs a Git working tree, and {context.root} is not the top of one"
        )
    yield from stale(context, head)
    if context.step is not None:
        yield from due(context.step, head)


if __name__ == "__main__":
    sys.exit(run_enforcer(ENFORCER, RULES, find_violations))
