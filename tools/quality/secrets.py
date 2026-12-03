"""The Secrets enforcer: nothing secret is tracked (02, 5.15, 7.3, 13.3; John's standing rule that
no secret and no `.env` file is ever committed).

    ./dev check secrets [--root <path>]

- `committed`: a tracked file named `.env` or `.env.<anything>` other than `.env.example`; a
  tracked file under a folder `.secrets/` or `.generated/`, at any depth; a private key block, or
  a token in a form of `tools/quality/secret-patterns.toml`, in a tracked file.

It reads what Git tracks, so its root is the top of a Git working tree. It skips nothing (7.3):
not the waiting list, not `tests/enforcers/` (whose planted `.env` is kept as `_dot_env` and is a
`.env` only in the repository its runner makes), not a large or a binary file.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Iterator
from pathlib import PurePosixPath

from _enforcer import Context, EnforcerError, Violation, run_enforcer
from _tree import Tree

ENFORCER = "secrets"
RULES = ("committed",)
DATA = "tools/quality/secret-patterns.toml"
PRIVATE_KEY = re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----")
HIDDEN_FOLDERS = (".secrets", ".generated")


def read_patterns(tree: Tree) -> list[tuple[str, re.Pattern[str]]]:
    rows = tree.read_toml(DATA).get("pattern", [])
    if not isinstance(rows, list):
        raise EnforcerError(f"{DATA}: [[pattern]] is not an array of tables")
    found = []
    for row in rows:
        name, pattern = row.get("name"), row.get("pattern")
        if not isinstance(name, str) or not isinstance(pattern, str):
            raise EnforcerError(f'{DATA}: a row lacks "name" or "pattern"')
        try:
            found.append((name, re.compile(pattern)))
        except re.error as error:
            what = f"the pattern of {name} does not compile: {error}"
            raise EnforcerError(f"{DATA}: {what}") from error
    return found


def judge_name(path: str) -> str | None:
    pure = PurePosixPath(path)
    if pure.name == ".env" or (pure.name.startswith(".env.") and pure.name != ".env.example"):
        return "a tracked .env file"
    folder = next((part for part in pure.parts[:-1] if part in HIDDEN_FOLDERS), None)
    return f"a tracked file under {folder}/" if folder else None


def judge_text(text: str, patterns: list[tuple[str, re.Pattern[str]]]) -> Iterator[tuple[int, str]]:
    for number, line in enumerate(text.splitlines(), start=1):
        if PRIVATE_KEY.search(line):
            yield number, "a private key block"
            continue
        form = next((name for name, pattern in patterns if pattern.search(line)), None)
        if form:
            yield number, f"a token of the form {form}"


def find_violations(context: Context) -> Iterator[Violation]:
    if not context.is_repository():
        where = context.root
        raise EnforcerError(f"it reads tracked files; {where} is not the top of a Git working tree")
    tree = Tree(context, skip_waiting=False)
    patterns = read_patterns(tree)
    for path in tree.every_file:  # every tracked file: the waiting list's and the plants' too
        wrong = judge_name(path)
        if wrong:
            yield Violation("committed", path, wrong)
            continue
        try:
            data = (tree.root / path).read_bytes()
        except OSError as error:
            raise EnforcerError(f"{path} cannot be read: {error}") from error
        # Any file, of any size: bytes that are not UTF-8 are read as the replacement character,
        # so a key or a token in a text part of a binary file is still seen.
        for line, what in judge_text(data.decode("utf-8", errors="replace"), patterns):
            yield Violation("committed", path, what, line)


if __name__ == "__main__":
    sys.exit(run_enforcer(ENFORCER, RULES, find_violations))
