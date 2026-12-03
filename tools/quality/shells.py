"""The Shells enforcer: thin shells stay thin, and generated files stay what generated them (02,
5.14, 7.3; R-02-14, R-02-33).

    ./dev check shells [--root <path>]

- `function`: a function longer than 40 lines in a file of `adapters/temporal/runtime/`.
- `binder`: a file under `interfaces/` longer than 300 lines.
- `generated`: a file of `adapters/postgres/wrappers/` whose bytes are not those of the contract
  package's `generated/wrappers/` copy; a source file of the package (`tables/`, `functions/`,
  `internal/`, `reads/`, `declarations.toml`) whose SHA-256 is not the one in
  `generated/manifest.json`. The limits are starting values (7.3): the measure that replaces each
  is the largest honest shell after build step 2.

The files `./dev docs` writes from the canon and the registry join `generated` with `./dev docs`.
The index of `./dev search` it also writes, `.generated/search-index.json`, does not: it is
untracked, is not among `docs_generated.py --check`'s paths, and the search reads it only while it
is fresh.
"""

from __future__ import annotations

import ast
import hashlib
import json
import sys
from collections.abc import Iterator

from _enforcer import Context, EnforcerError, Violation, run_enforcer
from _tree import REPOSITORY, SOURCE, Tree, run_tool

ENFORCER = "shells"
RULES = ("function", "binder", "generated")
MOST_FUNCTION_LINES = 40
MOST_BINDER_LINES = 300
RUNTIME = f"{SOURCE}/adapters/temporal/runtime"
INTERFACES = f"{SOURCE}/interfaces"
WRAPPERS = f"{SOURCE}/adapters/postgres/wrappers"
CONTRACT_PACKAGE = "packages/mission-control-db-contract"
MANIFEST = f"{CONTRACT_PACKAGE}/generated/manifest.json"
PACKAGE_WRAPPERS = f"{CONTRACT_PACKAGE}/generated/wrappers"
SOURCE_FOLDERS = ("tables", "functions", "internal", "reads")
DOCS_GENERATED = REPOSITORY / "tools" / "dev" / "docs_generated.py"
ENTRIES = "skills/mission-control/entries.json"
DECLARATIONS = "declarations.toml"


def find_functions(tree: Tree) -> Iterator[Violation]:
    for path in tree.files(RUNTIME, ".py"):
        for node in ast.walk(tree.parse(path)):
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                length = (node.end_lineno or node.lineno) - node.lineno + 1
                if length > MOST_FUNCTION_LINES:
                    yield Violation(
                        "function",
                        path,
                        f"{node.name} is {length} lines; a function of the runtime is at most "
                        f"{MOST_FUNCTION_LINES}",
                        node.lineno,
                    )


def find_binders(tree: Tree) -> Iterator[Violation]:
    for path in tree.files(INTERFACES):
        try:
            length = len(tree.read_text(path).splitlines())
        except EnforcerError:
            continue  # a file that is not text is no binder
        if length > MOST_BINDER_LINES:
            what = f"{length} lines; a file of interfaces/ is at most {MOST_BINDER_LINES}"
            yield Violation("binder", path, what)


def sha256_of(tree: Tree, path: str) -> str:
    return hashlib.sha256((tree.root / path).read_bytes()).hexdigest()


def find_wrappers(tree: Tree) -> Iterator[Violation]:
    for path in tree.files(WRAPPERS):
        copy = f"{PACKAGE_WRAPPERS}/{path.removeprefix(WRAPPERS + '/')}"
        own, theirs = tree.root / path, tree.root / copy
        if not theirs.is_file() or own.read_bytes() != theirs.read_bytes():
            name = copy.removeprefix(CONTRACT_PACKAGE + "/")
            yield Violation("generated", path, f"not the bytes of the package's {name}")


def read_manifest_sources(tree: Tree) -> dict[str, str]:
    try:
        manifest = json.loads(tree.read_text(MANIFEST))
        return {str(row["path"]): str(row["sha256"]) for row in manifest["sources"]}
    except (json.JSONDecodeError, KeyError, TypeError) as error:
        raise EnforcerError(f"{MANIFEST}: does not have the form of 5.14: {error}") from error


def find_sources(tree: Tree) -> Iterator[Violation]:
    if not tree.exists(MANIFEST) or not tree.is_read(MANIFEST):
        return
    recorded = read_manifest_sources(tree)
    sources = [f"{CONTRACT_PACKAGE}/{DECLARATIONS}"] + [
        path for folder in SOURCE_FOLDERS for path in tree.files(f"{CONTRACT_PACKAGE}/{folder}")
    ]
    for path in sorted(sources):
        if not tree.exists(path) or not tree.is_read(path):
            continue
        if recorded.get(path.removeprefix(CONTRACT_PACKAGE + "/")) != sha256_of(tree, path):
            yield Violation("generated", path, "its hash is not the one in generated/manifest.json")


def find_docs_generated(tree: Tree) -> Iterator[Violation]:
    """A committed file that `./dev docs` writes from the canon or the registry, and that differs
    from what its sources give (`tools/dev/docs_generated.py --check`, in the environment)."""
    if not (tree.root / "canon").is_dir() and not tree.exists(ENTRIES):
        return
    arguments = ["-X", "utf8", str(DOCS_GENERATED), "--root", str(tree.root), "--check"]
    done = run_tool("python", arguments, tree.root)
    if done.returncode not in (0, 1):
        said = (done.stderr or done.stdout).strip().splitlines()
        raise EnforcerError(f"{DOCS_GENERATED.name} exited {done.returncode}: {said[-1:]}")
    stale = [path for path in done.stdout.splitlines() if path]
    if done.returncode == 1 and not stale:  # no fail-open: a stale run must name its paths
        raise EnforcerError(f"{DOCS_GENERATED.name} exited 1 and named no path")
    for path in stale:
        if tree.is_read(path):
            yield Violation("generated", path, "not what ./dev docs writes from its sources")


def find_violations(context: Context) -> Iterator[Violation]:
    tree = Tree(context)
    yield from find_functions(tree)
    yield from find_binders(tree)
    yield from find_wrappers(tree)
    yield from find_sources(tree)
    yield from find_docs_generated(tree)


if __name__ == "__main__":
    sys.exit(run_enforcer(ENFORCER, RULES, find_violations))
