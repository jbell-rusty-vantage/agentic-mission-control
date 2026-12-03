"""The Doubles enforcer: no double of our own system in `src`, and every stand-in listed (02, 5.4,
7.3; R-02-11, R-02-26).

    ./dev check doubles [--root <path>] [--step <n>]

- `prefix`: a class under `src` whose name starts with `InMemory`, `Fake`, `Stub` or `Mock`.
- `tests`: a file under `src` imports from `tests`.
- `standin`: a row of `tools/quality/stand-ins.toml` whose `path` does not exist or, for a class, a
  function or a constant (a `name` that is an identifier), does not hold that name; or, with
  `--step <n>`, which `./dev gate <n>` passes, a row whose `ends_at_step` is n or less. A row whose
  `name` is a word for a step of a program is held by its `path` alone.
"""

from __future__ import annotations

import ast
import sys
from collections.abc import Iterator

from _enforcer import Context, EnforcerError, Violation, run_enforcer
from _tree import Tree, read_imports

ENFORCER = "doubles"
RULES = ("prefix", "tests", "standin")
DATA = "tools/quality/stand-ins.toml"
KEYS = ("name", "path", "stands_in_for", "specification", "ends_at_step")
PREFIXES = ("InMemory", "Fake", "Stub", "Mock")


def find_prefixes(tree: Tree, paths: list[str]) -> Iterator[Violation]:
    for path in paths:
        for node in ast.walk(tree.parse(path)):
            if isinstance(node, ast.ClassDef):
                prefix = next((p for p in PREFIXES if node.name.startswith(p)), None)
                if prefix:
                    what = f"{node.name} starts with {prefix}"
                    yield Violation("prefix", path, what, node.lineno)


def find_tests(tree: Tree, paths: list[str]) -> Iterator[Violation]:
    for path in paths:
        lines = {
            found.line
            for found in read_imports(tree.parse(path), path)
            if found.module == "tests" or found.module.startswith("tests.")
        }
        for line in sorted(lines):
            yield Violation("tests", path, "a file under src imports from tests", line)


def read_rows(tree: Tree) -> list[dict[str, object]]:
    rows = tree.read_toml(DATA).get("standin", [])
    if not isinstance(rows, list):
        raise EnforcerError(f"{DATA}: [[standin]] is not an array of tables")
    for number, row in enumerate(rows, start=1):
        missing = [key for key in KEYS if not isinstance(row, dict) or key not in row]
        if missing:
            raise EnforcerError(f'{DATA}: row {number} has no key "{missing[0]}"')
        step = row["ends_at_step"]
        if not isinstance(step, int) or isinstance(step, bool):
            raise EnforcerError(f"{DATA}: row {number}: ends_at_step {step!r} is not a step")
    return rows


def defines(module: ast.Module, name: str) -> bool:
    """True when a file declares the name: a class, a function, or a name assigned."""
    for node in ast.walk(module):
        if isinstance(node, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            if node.name == name:
                return True
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store) and node.id == name:
            return True
    return False


def find_standins(tree: Tree, step: int | None) -> Iterator[Violation]:
    for row in read_rows(tree):
        name, path, ends = str(row["name"]), str(row["path"]), int(str(row["ends_at_step"]))
        if not tree.exists(path):
            yield Violation("standin", DATA, f"{name}: {path} does not exist")
            continue
        if name.isidentifier() and path.endswith(".py") and not defines(tree.parse(path), name):
            yield Violation("standin", DATA, f"{name} is not in {path}")
            continue
        if step is not None and ends <= step:
            yield Violation("standin", path, f"{name} ends at step {ends}; delete it and its row")


def find_violations(context: Context) -> Iterator[Violation]:
    tree = Tree(context)
    paths = tree.files("src", ".py")
    yield from find_prefixes(tree, paths)
    yield from find_tests(tree, paths)
    yield from find_standins(tree, context.step)


if __name__ == "__main__":
    sys.exit(run_enforcer(ENFORCER, RULES, find_violations))
