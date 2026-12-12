"""The Imports enforcer: what each layer, process and folder may import (02, 5.3, 7.1 and 7.3).

    ./dev check imports [--root <path>]

Thirteen rules, each over the Python files under `src/` that are off the waiting list. Ten are
rules of the import graph, carried by import-linter (7.3, "The tool that carries the `imports`
rules is `import-linter`, with its contracts in `pyproject.toml`"): each is a contract of
`[tool.importlinter]` in the repository's `pyproject.toml`, of a type of `_contracts.py`.

- `layer` (import-linter's `layers`): a file imports from a later layer, in the order domain,
  application, adapters, interfaces, bootstrap. Today's sixth top-level package, `contracts`, counts
  as the domain (7.1).
- `driver` (`confined`, import-linter's `forbidden` for each list): a driver or an SDK of
  `tools/quality/imports.toml` is imported outside its one folder: `[drivers]` postgres, temporal
  and storage, `[providers.<p>]` and `[services.<s>]` (7.1, rule 5).
- `provider` (`provider`): a provider adapter, `adapters/providers/<p>/`, is imported by a file
  other than `bootstrap/work_process.py`, the files of `adapters/providers/conformance/` and its
  own; or a file imports a waiting provider's package: one of today's packages of the other
  providers (17.2), while the waiting list covers its folder (7.1; R-02-13).
- `workflow` (`workflow`): a file of `adapters/temporal/runtime/workflows/` imports anything of
  `application/`, or of `adapters/` but `adapters/temporal/runtime/` and `build_search_attributes`
  of `adapters/temporal/run_starter.py`.
- `cel` (`confined`): the CEL library (`[drivers].cel`) is imported outside
  `domain/engine/expressions/`.
- `contract` (import-linter's `forbidden`): the contract package is imported by a file other than
  `bootstrap/install.py`.

The next four hold the layers of an operation (the refactor's SPEC §3: a spec says what the
operation is, a handler makes one service call, the engine's door is an activity). Each is a
`forbidden_by_name` contract: its modules are name patterns (`application.*.*_handlers`), because
the domain files are prefixed and a planted tree holds one domain.

- `surface`: an operation spec, `application/<domain>/<domain>_surface.py`, imports an adapter, an
  interface, the bootstrap, a port, the dispatcher or a handler. A spec imports types only. Direct
  imports only: a spec takes a type from a module that may also hold a service, which imports ports.
- `handler`: a handler, `application/<domain>/<domain>_handlers.py`, imports an adapter, an
  interface, the bootstrap, a port, the dispatcher or a driver (asyncpg, temporalio, aioboto3,
  httpx). Every operation goes through a service, and the service imports its ports. Direct
  imports only, for that reason.
- `handler_independence`: one domain's handlers import another domain's handlers, directly or
  through a module between them. A use case that spans two domains belongs in a service.
- `engine_door`: the engine (`adapters/temporal/`, `application/engine/`, `domain/engine/`) or the
  scheduler or work process imports a handler, a spec or the dispatcher, directly or through a
  module between them. Not `interfaces/`: the two processes serve their health page from it.

The enforcer has grimp build the graph of the tree of `--root`, its `src/` first on the path, and
import-linter check the contracts of the repository's `pyproject.toml` on it, with the use case
behind `lint-imports`. Each import that breaks a contract becomes one line of 7.3, worded from the
import statement at its line. A graph holds an import of a module of the tree that exists, or of
an external package by its top-level name; an import of a module that is not there is no edge.

Three rules stay on the enforcer's own reading of each file's syntax tree (02's build question 50):

- `api`: `bootstrap/api_process.py`, or anything it imports, imports `adapters/temporal/runtime/`.
- `scheduler`: `bootstrap/scheduler_process.py`, or anything it imports, imports
  `adapters/storage/` or `adapters/providers/`.
- `application`: an identifier or a string (not a docstring) holds the name of an application,
  matched as a `word` row of `names.retired` matches. It reads no import.

The two process rules ask what a process loads (build question 34): every import of the process's
own file, and beyond it what a module imports when it is loaded, which is not an import inside a
function of another module, nor one under `if TYPE_CHECKING:`; and importing a module runs the
`__init__.py` of each package above it. A graph of imports knows neither when an import runs nor
the packages Python loads on the way, so no contract carries them. They follow an import into a
waiting file (7.1).

Every rule on a path judges the imported file's path whether it waits or not (7.1).
"""

from __future__ import annotations

import ast
import importlib
import sys
from collections import deque
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from _enforcer import Context, EnforcerError, Violation, run_enforcer
from _tree import (
    LAYERS,
    REPOSITORY,
    SOURCE,
    Import,
    Tree,
    declared_names,
    holds_word,
    module_of,
    read_imports,
    read_strings,
    split_words,
)

ENFORCER = "imports"
RULES = (
    "layer",
    "driver",
    "provider",
    "api",
    "workflow",
    "scheduler",
    "cel",
    "contract",
    "application",
    "surface",
    "handler",
    "handler_independence",
    "engine_door",
)
# The rules import-linter carries: the `id` of each contract of `[tool.importlinter]`.
CONTRACTS = (
    "layer",
    "driver",
    "provider",
    "workflow",
    "cel",
    "contract",
    "surface",
    "handler",
    "handler_independence",
    "engine_door",
)
DATA = "tools/quality/imports.toml"
PACKAGE = "mission_control"
DRIVER_KEYS = ("postgres", "temporal", "storage", "cel")
API_PROCESS = f"{SOURCE}/bootstrap/api_process.py"
SCHEDULER_PROCESS = f"{SOURCE}/bootstrap/scheduler_process.py"
PROVIDERS = f"{SOURCE}/adapters/providers"
RUNTIME = f"{SOURCE}/adapters/temporal/runtime"
STORAGE = f"{SOURCE}/adapters/storage"
RUN_STARTER = f"{PACKAGE}.adapters.temporal.run_starter"
SHARED_WITH_WORKFLOWS = "build_search_attributes"


@dataclass(frozen=True)
class Lists:
    """`tools/quality/imports.toml`, read (5.3)."""

    applications: tuple[str, ...]
    drivers: dict[str, tuple[str, ...]]
    providers: dict[str, tuple[str, ...]]
    services: dict[str, tuple[str, ...]]


def read_names(value: object, where: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise EnforcerError(f"{DATA}: {where} is not a list of strings")
    return tuple(value)


def read_packages(data: dict[str, object], table: str) -> dict[str, tuple[str, ...]]:
    found: dict[str, tuple[str, ...]] = {}
    section = data.get(table, {})
    if not isinstance(section, dict):
        raise EnforcerError(f"{DATA}: [{table}] is not a table")
    for name, row in section.items():
        if not isinstance(row, dict) or "packages" not in row:
            raise EnforcerError(f'{DATA}: [{table}.{name}] has no key "packages"')
        found[name] = read_names(row["packages"], f"[{table}.{name}].packages")
    return found


def read_lists(tree: Tree) -> Lists:
    """The data file, whole: the contracts read their lists from it too, so a file of the wrong
    shape stops the run here, with its reason (exit 2)."""
    data = tree.read_toml(DATA)
    if "applications" not in data:
        raise EnforcerError(f'{DATA}: no key "applications"')
    drivers = data.get("drivers")
    if not isinstance(drivers, dict):
        raise EnforcerError(f"{DATA}: no table [drivers]")
    for key in DRIVER_KEYS:
        if key not in drivers:
            raise EnforcerError(f'{DATA}: [drivers] has no key "{key}"')
    return Lists(
        applications=read_names(data["applications"], "applications"),
        drivers={key: read_names(value, f"[drivers].{key}") for key, value in drivers.items()},
        providers=read_packages(data, "providers"),
        services=read_packages(data, "services"),
    )


def is_under(path: str, folder: str) -> bool:
    return path.startswith(folder.rstrip("/") + "/")


def folder_of(module: str) -> str:
    """The folder a dotted module of Mission Control names, under `src/mission_control/`."""
    return module.replace(".", "/").removeprefix(PACKAGE + "/")


def layer_of_module(tree: Tree, module: str) -> int | None:
    """The rank of the layer a module of Mission Control is in; None for another package and for a
    file directly under `mission_control/`."""
    parts = module.split(".")
    if parts[0] != PACKAGE or len(parts) < 2:
        return None
    if parts[1] in LAYERS:
        return LAYERS.index(parts[1])
    return 0 if (tree.root / "src" / PACKAGE / parts[1]).is_dir() else None


# The rules import-linter carries
# -------------------------------


def check_contracts(tree: Tree) -> dict[str, list[dict[str, Any]]]:
    """The imports that break each contract of the repository's `pyproject.toml`, checked by
    import-linter on the tree (`_contracts.check_tree`), by the contract's `id`."""
    if str(REPOSITORY) not in sys.path:
        sys.path.append(str(REPOSITORY))  # the contract types: tools.quality._contracts
    contracts = importlib.import_module("tools.quality._contracts")
    found: dict[str, list[dict[str, Any]]] = contracts.check_tree(tree.root)
    missing = [rule for rule in CONTRACTS if rule not in found]
    if missing:
        raise EnforcerError(
            f"pyproject.toml: [tool.importlinter] has no contract with the id {', '.join(missing)}"
        )
    return found


def statements_at(tree: Tree, path: str, line: int) -> list[ast.Import | ast.ImportFrom]:
    return [
        node
        for node in ast.walk(tree.parse(path))
        if isinstance(node, ast.Import | ast.ImportFrom) and node.lineno == line
    ]


def modules_at(tree: Tree, path: str, line: int) -> list[str]:
    """The modules the import statements at the line name, in their order: a line is worded with
    the statement's words, as its reader sees them, not with the graph's module."""
    return [found.module for found in read_imports(tree.parse(path), path) if found.line == line]


def word_layers(
    tree: Tree, paths: dict[str, str], found: list[dict[str, Any]]
) -> Iterator[Violation]:
    seen: set[tuple[str, int, int]] = set()
    for item in found:
        path, line, imported = paths[item["importer"]], item["line"], item["imported"]
        own, other = layer_of_module(tree, item["lower"]), layer_of_module(tree, item["higher"])
        if own is None or other is None or (path, line, other) in seen:
            continue
        seen.add((path, line, other))
        stated = modules_at(tree, path, line)
        if item["direct"]:
            module = next((m for m in stated if layer_of_module(tree, m) == other), imported)
            reach = f"of the later layer {LAYERS[other]}"
        else:
            named = (m for m in stated if m == imported or imported.startswith(m + "."))
            module = next(named, imported)
            reach = f"through which it reaches the later layer {LAYERS[other]}"
        what = f"the {LAYERS[own]} layer imports {module}, {reach}"
        yield Violation("layer", path, what, line)


def word_drivers(paths: dict[str, str], found: list[dict[str, Any]]) -> Iterator[Violation]:
    seen: set[tuple[str, int, str]] = set()
    for item in found:
        path, line, package = paths[item["importer"]], item["line"], item["forbidden"]
        if (path, line, package) not in seen:
            seen.add((path, line, package))
            what = f"{package} is imported outside {folder_of(item['home'])}/"
            yield Violation("driver", path, what, line)


def word_providers(paths: dict[str, str], found: list[dict[str, Any]]) -> Iterator[Violation]:
    seen: set[tuple[str, int, str]] = set()
    for item in found:
        path, line = paths[item["importer"]], item["line"]
        if item["half"] == "adapter":
            key = ""
            what = (
                "a provider adapter is imported outside bootstrap/work_process.py and "
                "adapters/providers/conformance/"
            )
        else:
            key = item["package"]
            what = (
                f"a waiting provider's package, {folder_of(key)}/, is imported by a file off "
                "the waiting list"
            )
        if (path, line, key) not in seen:
            seen.add((path, line, key))
            yield Violation("provider", path, what, line)


def imported_names(node: ast.AST, path: str) -> Iterator[tuple[str, tuple[str, ...]]]:
    """Each module an import statement names, with the names taken from it."""
    if isinstance(node, ast.Import):
        for alias in node.names:
            yield alias.name, ()
    elif isinstance(node, ast.ImportFrom):
        statement = ast.Module(body=[node], type_ignores=[])
        stem = next(read_imports(statement, path)).module
        yield stem, tuple(alias.name for alias in node.names)


def allowed_in_workflow(module: str, names: tuple[str, ...]) -> bool:
    parts = module.split(".")
    if parts[:2] == [PACKAGE, "application"]:
        return False
    if parts[:2] != [PACKAGE, "adapters"]:
        return True
    if parts[:4] == [PACKAGE, "adapters", "temporal", "runtime"]:
        return True
    return module == RUN_STARTER and names == (SHARED_WITH_WORKFLOWS,)


def word_workflows(
    tree: Tree, paths: dict[str, str], found: list[dict[str, Any]]
) -> Iterator[Violation]:
    """A line for each module the statement names that a workflow may not import; the graph's
    module when the statement names it only through a package (`from mission_control import
    application`)."""
    seen: set[tuple[str, int, str]] = set()
    for item in found:
        path, line = paths[item["importer"]], item["line"]
        named = [
            module
            for node in statements_at(tree, path, line)
            for module, names in imported_names(node, path)
            if not allowed_in_workflow(module, names)
        ]
        for module in named or [item["imported"]]:
            if (path, line, module) not in seen:
                seen.add((path, line, module))
                yield Violation("workflow", path, f"a workflow imports {module}", line)


def word_lines(
    rule: str, what: str, paths: dict[str, str], found: list[dict[str, Any]]
) -> Iterator[Violation]:
    """One line for each line of a file that breaks the rule, all in the same words."""
    for path, line in sorted({(paths[item["importer"]], item["line"]) for item in found}):
        yield Violation(rule, path, what, line)


def word_doors(
    rule: str, what: str, tree: Tree, paths: dict[str, str], found: list[dict[str, Any]]
) -> Iterator[Violation]:
    """One line for each line of a file that breaks one of the layer rules of an operation, naming
    the module its statement imports; when that module only leads to the forbidden one, the line
    names that one too. `what` is worded with `{module}`; one import can reach two forbidden
    modules (a package and its module), so a file and line give one line."""
    seen: set[tuple[str, int]] = set()
    for item in found:
        path, line, imported = paths[item["importer"]], item["line"], item["imported"]
        if (path, line) in seen:
            continue
        seen.add((path, line))
        stated = modules_at(tree, path, line)
        named = [m for m in stated if m == imported or imported.startswith(m + ".")]
        module = max(named, key=len, default=imported)
        worded = what.format(module=module)
        forbidden = item["forbidden"]
        if not (module == forbidden or module.startswith(forbidden + ".")):
            worded += f", through which it reaches {forbidden}"
        yield Violation(rule, path, worded, line)


def in_order(violations: Iterator[Violation]) -> list[Violation]:
    return sorted(violations, key=lambda v: (v.path, v.line or 0, v.message))


# The rules the enforcer reads itself
# -----------------------------------


def resolve(tree: Tree, module: str) -> list[str]:
    """The files that importing a module of Mission Control runs: the module's own file and the
    `__init__.py` of each package above it, those that exist under the root."""
    parts = module.split(".")
    if parts[0] != PACKAGE:
        return []
    files = []
    for end in range(1, len(parts) + 1):
        base = "src/" + "/".join(parts[:end])
        for candidate in (f"{base}/__init__.py", f"{base}.py"):
            if (tree.root / candidate).is_file():
                files.append(candidate)
                break
    return files


def is_type_checking(node: ast.If) -> bool:
    test = node.test
    return (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING") or (
        isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"
    )


def load_time_statements(body: list[ast.stmt]) -> Iterator[ast.stmt]:
    """The import statements a module runs when it is imported: not those in a function's body,
    nor in the body of `if TYPE_CHECKING:`, which no process runs."""
    for node in body:
        if isinstance(node, ast.Import | ast.ImportFrom):
            yield node
        elif isinstance(node, ast.If) and not is_type_checking(node):
            yield from load_time_statements(node.body)
            yield from load_time_statements(node.orelse)
        elif isinstance(node, ast.If):
            yield from load_time_statements(node.orelse)
        elif isinstance(node, ast.Try | ast.TryStar):
            for part in (node.body, node.orelse, node.finalbody):
                yield from load_time_statements(part)
            for handler in node.handlers:
                yield from load_time_statements(handler.body)
        elif isinstance(node, ast.With | ast.ClassDef):
            yield from load_time_statements(node.body)


def load_time_imports(tree: Tree, path: str) -> Iterator[Import]:
    """What importing the file imports (`imports.api`, `imports.scheduler`): a process loads what
    its modules import when they are imported, and nothing a function imports until it is called."""
    statements = list(load_time_statements(tree.parse(path).body))
    yield from read_imports(ast.Module(body=statements, type_ignores=[]), path)


def reaches(tree: Tree, start: str, forbidden: tuple[str, ...]) -> Iterator[tuple[int, str]]:
    """For each import line of `start`, the first forbidden folder that the import reaches,
    following the imports made at load time through every file, waiting or not (7.1)."""
    edges: dict[str, list[str]] = {}

    def files_imported_by(path: str) -> list[str]:
        if path not in edges:
            try:
                imported = list(load_time_imports(tree, path))
            except EnforcerError:
                imported = []  # a file that does not parse imports nothing here; `lint` names it
            edges[path] = [p for found in imported for p in resolve(tree, found.module)]
        return edges[path]

    by_line: dict[int, list[str]] = {}
    # Every import of the process's own file counts, inside a function too: the process runs them.
    for found in read_imports(tree.parse(start), start):
        by_line.setdefault(found.line, []).extend(resolve(tree, found.module))
    for line in sorted(by_line):
        queue = deque(by_line[line])
        visited: set[str] = set()
        while queue:
            path = queue.popleft()
            if path in visited:
                continue
            visited.add(path)
            hit = next((folder for folder in forbidden if is_under(path, folder)), None)
            if hit is not None:
                yield line, hit
                break
            queue.extend(files_imported_by(path))


def find_process_reach(
    tree: Tree, rule: str, start: str, forbidden: tuple[str, ...], process: str
) -> Iterator[Violation]:
    if not (tree.root / start).is_file() or not tree.is_read(start):
        return
    for line, folder in reaches(tree, start, forbidden):
        yield Violation(
            rule, start, f"the {process} imports {folder.removeprefix(SOURCE + '/')}/", line
        )


def find_applications(tree: Tree, paths: list[str], lists: Lists) -> Iterator[Violation]:
    for path in paths:
        module = tree.parse(path)
        texts = [*declared_names(module), *read_strings(module)]
        texts += [(n.id, n.lineno) for n in ast.walk(module) if isinstance(n, ast.Name)]
        texts += [(n.attr, n.lineno) for n in ast.walk(module) if isinstance(n, ast.Attribute)]
        found = {
            (line, application)
            for text, line in texts
            for application in lists.applications
            if holds_word(split_words(text), application)
        }
        for line, application in sorted(found):
            yield Violation("application", path, f'names the application "{application}"', line)


def find_violations(context: Context) -> Iterator[Violation]:
    tree = Tree(context)
    lists = read_lists(tree)
    paths = tree.files("src", ".py")
    found = check_contracts(tree)
    modules = {module_of(path) or path: path for path in paths}
    yield from in_order(word_layers(tree, modules, found["layer"]))
    yield from in_order(word_drivers(modules, found["driver"]))
    yield from in_order(word_providers(modules, found["provider"]))
    yield from find_process_reach(tree, "api", API_PROCESS, (RUNTIME,), "API process")
    yield from in_order(word_workflows(tree, modules, found["workflow"]))
    yield from find_process_reach(
        tree, "scheduler", SCHEDULER_PROCESS, (STORAGE, PROVIDERS), "scheduler process"
    )
    cel = "the CEL library is imported outside domain/engine/expressions/"
    yield from word_lines("cel", cel, modules, found["cel"])
    contract = "the contract package is imported outside bootstrap/install.py"
    yield from word_lines("contract", contract, modules, found["contract"])
    yield from find_applications(tree, paths, lists)
    doors = (
        ("surface", "an operation spec imports {module}"),
        ("handler", "a handler imports {module}"),
        ("handler_independence", "a handler imports another domain's handlers, {module}"),
        ("engine_door", "the engine imports {module}, a door of the API"),
    )
    for rule, what in doors:
        yield from in_order(word_doors(rule, what, tree, modules, found[rule]))


if __name__ == "__main__":
    sys.exit(run_enforcer(ENFORCER, RULES, find_violations, needs="importlinter"))
