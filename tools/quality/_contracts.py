"""The types of the `imports` contracts that import-linter checks (specification 02, 7.1 and 7.3).

The contracts are in `[tool.importlinter]` of the repository's `pyproject.toml`, whose
`contract_types` names the classes of this file. `./dev check imports` checks them on the tree of
`--root` through import-linter's own use case, the one behind `lint-imports` (`check_tree`);
`lint-imports` run at the repository's top checks them on the repository.

Every enforcer skips the files of the waiting list as importers (7.1), and a contract has no such
list. So each contract first takes out of the graph it is given every import made by a file that no
enforcer reads (`_tree.Tree`): one on the waiting list of the tree the graph was built from, or, in
a Git working tree, one outside the index. That tree is where Python finds the root package, its
`src/`. The imported side is judged by its path, whether it waits or not (7.1).

- `layers_off_the_list`: import-linter's `layers`, on the imports of the files off the list.
- `forbidden_off_the_list`: import-linter's `forbidden`, the same.
- `confined`: each list of packages of a data file of the tree (`tools/quality/imports.toml`) is
  imported only in its one home: one `forbidden` contract for each list, with only direct imports
  and its home's imports ignored.
- `provider`: a provider adapter is imported only by its own files and the allowed importers; and
  no file imports one of today's provider packages while the waiting list covers it.
- `workflow`: a workflow imports nothing of the forbidden packages but the allowed modules, and the
  allowed names of one module.
- `forbidden_by_name`: import-linter's `forbidden`, on the modules of the graph whose names match
  patterns that may replace part of a name (`mission_control.application.*.*_handlers`), which
  import-linter's own wildcards cannot; a side that matches nothing in a tree keeps the contract.

Each check gives, in its metadata `imports`, every import that breaks the contract: the importer,
the imported module and the line, and what the enforcer words them with.

Not an enforcer (its name starts with `_`), and not standard library only: it imports import-linter
and grimp, so only a run in the repository's environment loads it (`run_enforcer`'s `needs`).
"""

from __future__ import annotations

import ast
import contextlib
import copy
import importlib
import importlib.util
import io
import re
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

FOLDER = Path(__file__).resolve().parent
if str(FOLDER) not in sys.path:
    sys.path.append(str(FOLDER))  # after the standard library: see _launch.py

# The folder is not a package, and import-linter's `api` configures its settings when imported.
import grimp  # noqa: E402
import importlinter.api  # noqa: E402, F401
from _enforcer import Context, EnforcerError  # noqa: E402
from _tree import REPOSITORY, Tree, module_of, read_imports  # noqa: E402
from importlinter import Contract, ContractCheck, fields, output  # noqa: E402
from importlinter.application import use_cases  # noqa: E402
from importlinter.contracts.forbidden import ForbiddenContract  # noqa: E402
from importlinter.contracts.layers import LayersContract  # noqa: E402

PACKAGE = "mission_control"
CONFIGURATION = REPOSITORY / "pyproject.toml"
# The trees the contracts of one check read, by root; emptied by `reading`.
_trees: dict[Path, Tree] = {}

Found = dict[str, Any]


def within(module: str, package: str) -> bool:
    """True when a dotted module is the package or inside it."""
    return module == package or module.startswith(package + ".")


def path_of(module: str) -> str:
    """The path under `src/` that a dotted module names, as a folder."""
    return "src/" + module.replace(".", "/")


def root_package(session_options: dict[str, Any]) -> str:
    packages = session_options["root_packages"]
    if len(packages) != 1:
        raise EnforcerError(f"the contracts name one root package, not {packages}")
    return str(packages[0])


def locate_tree(package: str) -> Tree:
    """The tree whose `src/` holds the root package, where Python finds it: the tree grimp built
    the graph from."""
    spec = importlib.util.find_spec(package)
    if spec is None or not spec.submodule_search_locations:
        raise EnforcerError(f"the package {package} is not found on the path")
    root = Path(next(iter(spec.submodule_search_locations))).resolve().parents[1]
    if root not in _trees:
        _trees[root] = Tree(Context(root=root, base=None, step=None))
    return _trees[root]


def read_modules(tree: Tree) -> dict[str, str]:
    """The module of each file under `src/` that an enforcer reads, with its path."""
    found: dict[str, str] = {}
    for path in tree.files("src", ".py"):
        module = module_of(path)
        if module:
            found[module] = path
    return found


def judge(contract: Contract, graph: grimp.ImportGraph) -> Tree:
    """Take out of the graph every import made by a module of the root package whose file no
    enforcer reads (7.1); the tree the graph was built from."""
    package = root_package(contract.session_options)
    tree = locate_tree(package)
    read = read_modules(tree)
    for module in sorted(graph.modules):
        if within(module, package) and module not in read:
            for imported in graph.find_modules_directly_imported_by(module):
                graph.remove_import(importer=module, imported=imported)
    return tree


def links(graph: grimp.ImportGraph, importer: str, imported: str, **more: Any) -> list[Found]:
    """One entry for each line on which the importer imports the imported module."""
    return [
        {"importer": importer, "imported": imported, "line": detail["line_number"], **more}
        for detail in graph.get_import_details(importer=importer, imported=imported)
    ]


def chain_heads(check: ContractCheck) -> list[Found]:
    """The first import of each chain a `forbidden` check found, with the forbidden module."""
    found: list[Found] = []
    for chains in check.metadata["invalid_chains"]:
        for chain in chains["chains"]:
            head = chain[0]
            found += [
                {
                    "importer": head["importer"],
                    "imported": head["imported"],
                    "line": line,
                    "forbidden": chains["upstream_module"],
                }
                for line in head["line_numbers"]
            ]
    return found


def render_imports(check: ContractCheck) -> None:
    for found in check.metadata["imports"]:
        line = f"- {found['importer']} -> {found['imported']} (l.{found['line']})"
        output.print_error(line, bold=False)
    output.new_line()


class LayersOffTheList(LayersContract):
    """import-linter's `layers`, on the imports of the files off the waiting list."""

    def check(self, graph: grimp.ImportGraph, verbose: bool) -> ContractCheck:
        judge(self, graph)
        check = super().check(graph, verbose)
        found: list[Found] = []
        for dependency in check.metadata["invalid_dependencies"]:
            for route in dependency["routes"]:
                for link in [route["chain"][0], *route["extra_firsts"]]:
                    found += [
                        {
                            "importer": link["importer"],
                            "imported": link["imported"],
                            "line": line,
                            "lower": dependency["importer"],
                            "higher": dependency["imported"],
                            "direct": len(route["chain"]) == 1,
                        }
                        for line in link["line_numbers"]
                    ]
        check.metadata["imports"] = found
        return check


class ForbiddenOffTheList(ForbiddenContract):
    """import-linter's `forbidden`, on the imports of the files off the waiting list."""

    def check(self, graph: grimp.ImportGraph, verbose: bool) -> ContractCheck:
        judge(self, graph)
        check = super().check(graph, verbose)
        check.metadata["imports"] = chain_heads(check)
        return check


def walk_lists(
    value: object, parts: list[str], home: str, data: str, key: str
) -> Iterator[tuple[tuple[str, ...], str]]:
    """The lists a dotted key names in a data file, each with its home; a `*` of the key stands
    for every name of a table, and stands for that name in the home too."""
    if not parts:
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            raise EnforcerError(f"{data}: {key} is not a list of strings")
        yield tuple(value), home
        return
    if not isinstance(value, dict):
        raise EnforcerError(f"{data}: {key} is not a table")
    first, rest = parts[0], parts[1:]
    if first == "*":
        for name, inner in value.items():
            yield from walk_lists(inner, rest, home.replace("*", name, 1), data, key)
    elif first in value:
        yield from walk_lists(value[first], rest, home, data, key)
    elif not rest or rest[0] != "*":
        raise EnforcerError(f'{data}: no key "{key}"')


class ConfinedContract(Contract):
    """Each list of packages of a data file of the tree is imported only in its one home.

    `homes` is a list of `<dotted key of the data file> -> <home module>`, such as
    `drivers.postgres -> mission_control.adapters.postgres`; a `*` stands for each name of a table,
    as in `providers.*.packages -> mission_control.adapters.providers.*`. Each list is checked by
    import-linter's `forbidden`: the root package may not import it directly, but its home may.
    """

    type_name = "confined"

    data = fields.StringField()
    homes = fields.ListField(subfield=fields.StringField())

    def read_homes(self, tree: Tree) -> list[tuple[tuple[str, ...], str]]:
        table = tree.read_toml(str(self.data))
        found: list[tuple[tuple[str, ...], str]] = []
        for line in self.homes:
            key, arrow, home = (part.strip() for part in line.partition("->"))
            if not arrow or not key or not home:
                what = f'"{line}" is not "<key> -> <home>"'
                raise EnforcerError(f"the contract {self.name}: {what}")
            found += walk_lists(table, key.split("."), home, str(self.data), key)
        return found

    def check(self, graph: grimp.ImportGraph, verbose: bool) -> ContractCheck:
        tree = judge(self, graph)
        package = root_package(self.session_options)
        found: list[Found] = []
        for packages, home in self.read_homes(tree):
            present = sorted(p for p in packages if p in graph.modules)
            if not present:
                continue
            forbidden = ForbiddenContract(
                name=f"{self.name}: {home}",
                session_options=self.session_options,
                contract_options={
                    "source_modules": [package],
                    "forbidden_modules": present,
                    "ignore_imports": [
                        f"{h} -> {p}" for p in present for h in (home, home + ".**")
                    ],
                    "allow_indirect_imports": "true",
                    "unmatched_ignore_imports_alerting": "none",
                },
            )
            checked = forbidden.check(copy.deepcopy(graph), verbose)
            found += [{**item, "home": home} for item in chain_heads(checked)]
        return ContractCheck(kept=not found, metadata={"imports": found})

    def render_broken_contract(self, check: ContractCheck) -> None:
        render_imports(check)


def name_pattern(pattern: str) -> re.Pattern[str]:
    """A dotted pattern as a regular expression: each part is a name, or holds `*` (any letters
    but a dot) and `?` (one letter but a dot); a part `**` is one or more parts, as in
    import-linter."""
    parts = [
        r"[^.]+(?:\.[^.]+)*"
        if part == "**"
        else re.escape(part).replace(r"\*", "[^.]*").replace(r"\?", "[^.]")
        for part in pattern.split(".")
    ]
    return re.compile(r"\.".join(parts))


class ForbiddenByName(Contract):
    """import-linter's `forbidden`, on the modules of the graph whose names match the patterns of
    `source_modules` and `forbidden_modules`.

    import-linter's own wildcards replace whole names only, and its `forbidden` refuses a named
    module that a tree lacks; the domain files are prefixed (`catalog_handlers`) and a planted tree
    holds one domain. So each side is resolved here to the modules present (as `confined` does),
    and the contract is kept when either side matches nothing.
    """

    type_name = "forbidden_by_name"

    source_modules = fields.ListField(subfield=fields.StringField())
    forbidden_modules = fields.ListField(subfield=fields.StringField())
    allow_indirect_imports = fields.BooleanField(required=False, default=False)

    def check(self, graph: grimp.ImportGraph, verbose: bool) -> ContractCheck:
        judge(self, graph)
        sources, forbidden = (
            sorted(m for m in graph.modules if any(p.fullmatch(m) for p in patterns))
            for patterns in (
                [name_pattern(p) for p in self.source_modules],
                [name_pattern(p) for p in self.forbidden_modules],
            )
        )
        if not sources or not forbidden:
            return ContractCheck(kept=True, metadata={"imports": []})
        contract = ForbiddenContract(
            name=self.name,
            session_options=self.session_options,
            contract_options={
                "source_modules": sources,
                "forbidden_modules": forbidden,
                "allow_indirect_imports": str(self.allow_indirect_imports).lower(),
            },
        )
        found = chain_heads(contract.check(copy.deepcopy(graph), verbose))
        return ContractCheck(kept=not found, metadata={"imports": found})

    def render_broken_contract(self, check: ContractCheck) -> None:
        render_imports(check)


class ProviderContract(Contract):
    """A provider adapter is imported only by its own files and the allowed importers; and no file
    imports a waiting provider's package (02, 7.1 and 7.3, `imports.provider`).

    An adapter is a package directly under `adapters` that is not one of `shared`. A package of
    `today_providers` waits while an entry of the tree's waiting list covers its folder; a file off
    the list may not import it, an allowed importer neither (R-02-13: composed by no entry point).
    """

    type_name = "provider"

    adapters = fields.StringField()
    shared = fields.ListField(subfield=fields.StringField())
    importers = fields.ListField(subfield=fields.StringField())
    today_providers = fields.ListField(subfield=fields.StringField())

    def adapter_of(self, module: str) -> str | None:
        prefix = f"{self.adapters}."
        if not module.startswith(prefix):
            return None
        adapter = prefix + module.removeprefix(prefix).split(".")[0]
        return None if adapter in self.shared else adapter

    def check(self, graph: grimp.ImportGraph, verbose: bool) -> ContractCheck:
        tree = judge(self, graph)
        waiting = [p for p in self.today_providers if tree.is_waiting(path_of(p))]
        found: list[Found] = []
        for importer in sorted(m for m in read_modules(tree) if m in graph.modules):
            allowed = any(within(importer, m) for m in self.importers)
            for imported in sorted(graph.find_modules_directly_imported_by(importer)):
                adapter = self.adapter_of(imported)
                if adapter and not allowed and not within(importer, adapter):
                    found += links(graph, importer, imported, half="adapter", package=adapter)
                package = next((p for p in waiting if within(imported, p)), None)
                if package and not within(importer, package):
                    found += links(graph, importer, imported, half="waiting", package=package)
        return ContractCheck(kept=not found, metadata={"imports": found})

    def render_broken_contract(self, check: ContractCheck) -> None:
        render_imports(check)


def stem_of(node: ast.ImportFrom, path: str) -> str:
    """The module a `from ... import` statement takes its names from, made absolute."""
    return next(read_imports(ast.Module(body=[node], type_ignores=[]), path)).module


def takes_only(tree: Tree, path: str, line: int, module: str, names: frozenset[str]) -> bool:
    """True when each import statement at the line that imports the module is `from <module>
    import` of some of the names, and nothing else."""
    reaching: list[ast.Import | ast.ImportFrom] = []
    for node in ast.walk(tree.parse(path)):
        if isinstance(node, ast.Import | ast.ImportFrom) and node.lineno == line:
            statement = ast.Module(body=[node], type_ignores=[])
            if any(within(found.module, module) for found in read_imports(statement, path)):
                reaching.append(node)
    return bool(names and reaching) and all(
        isinstance(node, ast.ImportFrom)
        and stem_of(node, path) == module
        and {alias.name for alias in node.names} <= names
        for node in reaching
    )


class WorkflowContract(Contract):
    """A file of `workflows` imports nothing of `forbidden_modules` but what is inside
    `allowed_modules`, and from a module of `allowed_names` (`<module>: <name>`) those names alone
    (02, 7.3, `imports.workflow`)."""

    type_name = "workflow"

    workflows = fields.StringField()
    forbidden_modules = fields.ListField(subfield=fields.StringField())
    allowed_modules = fields.ListField(subfield=fields.StringField())
    allowed_names = fields.ListField(subfield=fields.StringField(), required=False)

    def read_names(self) -> dict[str, frozenset[str]]:
        names: dict[str, set[str]] = {}
        for line in self.allowed_names or []:
            module, colon, name = (part.strip() for part in line.partition(":"))
            if not colon or not module or not name:
                what = f'"{line}" is not "<module>: <name>"'
                raise EnforcerError(f"the contract {self.name}: {what}")
            names.setdefault(module, set()).add(name)
        return {module: frozenset(found) for module, found in names.items()}

    def check(self, graph: grimp.ImportGraph, verbose: bool) -> ContractCheck:
        tree = judge(self, graph)
        read = read_modules(tree)
        names = self.read_names()
        found: list[Found] = []
        for importer in sorted(m for m in read if within(m, str(self.workflows))):
            if importer not in graph.modules:
                continue
            for imported in sorted(graph.find_modules_directly_imported_by(importer)):
                forbidden = any(within(imported, m) for m in self.forbidden_modules)
                if not forbidden or any(within(imported, m) for m in self.allowed_modules):
                    continue
                allowed = names.get(imported, frozenset())
                found += [
                    item
                    for item in links(graph, importer, imported)
                    if not takes_only(tree, read[importer], item["line"], imported, allowed)
                ]
        return ContractCheck(kept=not found, metadata={"imports": found})

    def render_broken_contract(self, check: ContractCheck) -> None:
        render_imports(check)


@contextlib.contextmanager
def reading(root: Path) -> Iterator[None]:
    """While import-linter builds and checks a graph, Python finds the root package in `<root>/src`
    alone: that folder first on the path, no other entry that holds the package, and no copy of it
    already imported. The repository's top is on the path, for the contract types of this file.
    The path and the imported modules are as they were after."""
    path, imported = list(sys.path), sys.modules.pop(PACKAGE, None)
    others = [entry for entry in path if not (Path(entry or ".") / PACKAGE).is_dir()]
    if str(REPOSITORY) not in others:
        others.append(str(REPOSITORY))
    sys.path[:] = [str((root / "src").resolve()), *others]
    importlib.invalidate_caches()
    _trees.clear()
    try:
        yield
    finally:
        sys.path[:] = path
        if imported is not None:
            sys.modules[PACKAGE] = imported
        importlib.invalidate_caches()
        _trees.clear()


def check_tree(root: Path, configuration: Path = CONFIGURATION) -> dict[str, list[Found]]:
    """Check the contracts of `configuration` on the tree at `root`, with import-linter's use case
    `create_report`: the graph grimp builds from `<root>/src`, each contract checked on its own
    copy. For each contract, by its `id`, the imports that break it; EnforcerError when the check
    could not be made. import-linter's progress display, which a terminal would show, is dropped."""
    options = use_cases.read_user_options(str(configuration))
    with reading(root), contextlib.redirect_stdout(io.StringIO()):
        try:
            report = use_cases.create_report(options, cache_dir=None)
        except EnforcerError:
            raise
        except Exception as error:  # what `lint-imports` reports as a run it could not make
            raise EnforcerError(f"import-linter could not check the contracts: {error}") from error
    if report.could_not_run:
        invalid = "; ".join(
            f"{name}: {problem.errors}" for name, problem in report.invalid_contract_options.items()
        )
        raise EnforcerError(f"{configuration.name}: a contract's options are invalid: {invalid}")
    found: dict[str, list[Found]] = {}
    for contract, check in report.get_contracts_and_checks():
        imports = check.metadata.get("imports", [])
        if not check.kept and not imports:
            raise EnforcerError(f"the contract {contract.name} is broken and names no import")
        found[str(contract.contract_options.get("id", contract.name))] = imports
    return found
