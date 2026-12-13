"""The Names enforcer: one name for each file, no retired word, the patterns of 7.2 marked N, a
home for every file, and tests in their five folders (02, 5.2, 5.5, 7.1, 7.2, 7.3).

    ./dev check names [--root <path>]

- `unique`: two Python files under `src` with one name, `__init__.py` apart; among the files off
  the waiting list only (7.3).
- `retired`: a file name or an identifier under `src` or `packages` that a `word` row or a `name`
  row of `tools/quality/retired-names.toml` matches (5.5). The identifiers are those a file
  declares; a SQL file's are its words outside comments and strings. Folder names are not read.
- `pattern`: a name that breaks a row of 7.2 marked N: the home of an entry of
  `.sdlc/modules.json` not named for the module; a folder under `src` that is not one lower-case
  word or two joined by `_`; a file of `application/ports/` (but `faults.py`) not
  `<module>_port.py` holding `<Module>Port`; a file `adapters/postgres/postgres_<module>.py` not
  holding `Postgres<Module>`; a string that starts `MC_` and is not `MC_` and upper-case words
  joined by `_`, or the environment read outside `bootstrap/`; a Temporal workflow type that is not
  `mc.<what>.v<n>` or `mc.<what>.<kind>.v<n>`; an acceptance file not `test_` and a key.
- `module`: an entry of `.sdlc/modules.json` whose path does not exist, or whose `layer` is not the
  first folder of its home; a file under `src/mission_control` that no entry covers, or two do.
  `__init__.py`, `py.typed`, `release.py`, `shipped/` and `adapters/postgres/wrappers/` need none.
- `test`: a test file outside the five folders of `tests/`; a file of `tests/checks/` whose first
  line is not its `Defect:` line.
- `operations` (U16): every operation has one name, spelled once, in its spec. It fails on a
  current operation (a key of `entries` in `.generated/registry.json`) whose name is an old one
  (an `old` of `tools/quality/retired-operations.toml`, which `./dev docs` writes from the specs);
  on a Python string under `src/mission_control/` that is a current name, or an old name holding
  `_`, outside the specs and their domain's declaration (`application/*/*_surface.py`,
  `*_handlers.py`), `domain/surface/` and the generated
  wrappers; and on a SQL string literal of the contract package's `functions/`, `internal/`,
  `tables/` or `reads/` that is one, but `functions/put_scoped_principal.sql`'s list. The eleven
  ordinary words that were operations (`start`, `open`, `find`, ...) are never judged as strings.

`.sdlc/modules.json` is read when it is off the waiting list: while it waits, `module` and the
first test of `pattern` hold nothing (7.1).
"""

from __future__ import annotations

import ast
import json
import re
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import PurePosixPath

from _enforcer import Context, EnforcerError, Violation, run_enforcer
from _tree import SOURCE, Tree, camel_case, declared_names, holds_word, map_parents, split_words
from documents import MODULES, read_modules

ENFORCER = "names"
RULES = ("unique", "retired", "pattern", "module", "test", "operations")
RETIRED = "tools/quality/retired-names.toml"
RETIRED_OPERATIONS = "tools/quality/retired-operations.toml"
SNAPSHOT = ".generated/registry.json"
# Old operation names that are also ordinary words: as strings they mean the word, so they are not
# judged (a journal source 'start', a reply key 'check').
ORDINARY_WORDS = frozenset(
    {"start", "open", "find", "check", "fit", "describe", "orient", "compose", "submit", "approve",
     "validate"}
)  # fmt: skip
# A domain's specs (`<domain>_surface.py`) and its declaration, whose `services` and `merged`
# tables are keyed by operation name (`DOMAIN`, at the end of `<domain>_handlers.py`, SPEC P-9).
SPEC_FILE = re.compile(r"^src/mission_control/application/[a-z_]+/[a-z_]+_(surface|handlers)\.py$")
NAME_HOMES = (
    "src/mission_control/domain/surface/",
    "src/mission_control/adapters/postgres/wrappers/",
)
CONTRACT_SQL = tuple(
    f"packages/mission-control-db-contract/{folder}/"
    for folder in ("functions", "internal", "tables", "reads")
)
SCOPED_PERSON_LIST = "packages/mission-control-db-contract/functions/put_scoped_principal.sql"
SQL_STRING = re.compile(r"'((?:[^']|'')*)'")
MATCHES = ("word", "name", "review")
FOLDER = re.compile(r"^[a-z][a-z0-9]*(_[a-z][a-z0-9]*)?$")
SETTING = re.compile(r"^MC_[A-Z0-9]+(_[A-Z0-9]+)*$")
SETTING_LIKE = re.compile(r"^MC_[A-Za-z0-9_]+$")
WORKFLOW_TYPE = re.compile(r"^mc\.[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)?\.v[0-9]+$")
ACCEPTANCE_FILE = re.compile(r"^test_[0-9]{2}(_[a-z0-9]+)+\.py$")
TEST_FILE = re.compile(r"^(test_.*|.*_test)\.py$")
TEST_FOLDERS = ("acceptance", "tables", "checks", "enforcers", "conformance")
PORTS = f"{SOURCE}/application/ports"
POSTGRES = f"{SOURCE}/adapters/postgres"
BOOTSTRAP = f"{SOURCE}/bootstrap"
NEEDS_NO_ENTRY = (
    f"{SOURCE}/release.py",
    f"{SOURCE}/shipped/",
    f"{SOURCE}/adapters/postgres/wrappers/",
)
SQL_WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
SQL_NOISE = re.compile(r"--[^\n]*|'(?:[^']|'')*'|\"(?:[^\"]|\"\")*\"")


@dataclass(frozen=True)
class RetiredWord:
    word: str
    match: str
    excepts: tuple[str, ...]


@dataclass(frozen=True)
class Entry:
    name: str
    layer: str
    paths: tuple[str, ...]


# ------------------------------------------------------------------------------------- unique


def find_unique(tree: Tree) -> Iterator[Violation]:
    first: dict[str, str] = {}
    for path in tree.files("src", ".py"):
        name = PurePosixPath(path).name
        if name == "__init__.py":
            continue
        if name in first:
            yield Violation("unique", path, f"{name} is also {first[name]}")
        else:
            first[name] = path


# ------------------------------------------------------------------------------------ retired


def read_retired(tree: Tree) -> list[RetiredWord]:
    rows = tree.read_toml(RETIRED).get("retired", [])
    if not isinstance(rows, list):
        raise EnforcerError(f"{RETIRED}: [[retired]] is not an array of tables")
    found = []
    for row in rows:
        word, match = row.get("word"), row.get("match")
        if not isinstance(word, str) or not word:
            raise EnforcerError(f'{RETIRED}: a row has no key "word"')
        if not isinstance(row.get("written"), str):
            raise EnforcerError(f'{RETIRED}: row "{word}" has no key "written"')
        if match not in MATCHES:
            what = f'match "{match}" is not word, name or review'
            raise EnforcerError(f'{RETIRED}: row "{word}": {what}')
        found.append(RetiredWord(word, str(match), tuple(row.get("except", []))))
    return found


def judge_name(
    name: str, rows: list[RetiredWord], whole_name_rows: bool, path: str = ""
) -> str | None:
    """What is wrong with a name, or None: the first `word` row it holds, or, where the name is a
    file's or a class's, the `name` row it is. A `name` row's `except` lists the paths of files
    that keep the name for another thing than the retired module (10's table `sandbox`)."""
    words = split_words(name)
    for row in rows:
        if row.match == "word" and holds_word(words, row.word, row.excepts):
            return f'"{name}" holds the retired word "{row.word}"'
        if (
            row.match == "name"
            and whole_name_rows
            and "_".join(words) == row.word
            and path not in row.excepts
        ):
            return f'"{name}" is the retired module name "{row.word}"'
    return None


def sql_words(text: str) -> Iterator[tuple[str, int]]:
    for number, line in enumerate(SQL_NOISE.sub(" ", text).splitlines(), start=1):
        for word in SQL_WORD.findall(line):
            yield word, number


def find_retired(tree: Tree) -> Iterator[Violation]:
    rows = read_retired(tree)
    # An identifier's verdict depends only on its text and whether it is a class's name, so each
    # is judged once: the schema snapshots of the contract package alone hold about two million
    # (word, line) pairs but under two thousand distinct words. The findings are the same.
    judged: dict[tuple[str, bool], str | None] = {}
    for path in [*tree.files("src"), *tree.files("packages")]:
        pure = PurePosixPath(path)
        wrong = judge_name(pure.stem, rows, whole_name_rows=True, path=path)
        if wrong:
            yield Violation("retired", path, wrong)
        if pure.suffix == ".py":
            module = tree.parse(path)
            classes = {n.name for n in ast.walk(module) if isinstance(n, ast.ClassDef)}
            names = sorted(set(declared_names(module)), key=lambda item: (item[1], item[0]))
        elif pure.suffix == ".sql":
            classes, names = set(), sorted(set(sql_words(tree.read_text(path))), key=lambda i: i[1])
        else:
            continue
        for name, line in names:
            key = (name, name in classes)
            if key not in judged:
                judged[key] = judge_name(name, rows, whole_name_rows=key[1])
            wrong = judged[key]
            if wrong:
                yield Violation("retired", path, wrong, line)


# ------------------------------------------------------------------------------------ pattern


def snake_case(name: str) -> str:
    return "_".join(split_words(name))


def read_entries(tree: Tree) -> list[Entry] | None:
    """The entries of `.sdlc/modules.json`, or None while it is absent or waits; read by the one
    reader of the file, `documents.read_modules`, which refuses an entry without a key of 5.2."""
    if not tree.exists(MODULES) or not tree.is_read(MODULES):
        return None
    entries = read_modules(tree.read_text(MODULES))
    return [Entry(str(e["name"]), str(e["layer"]), tuple(map(str, e["paths"]))) for e in entries]


def find_homes(entries: list[Entry] | None) -> Iterator[Violation]:
    for entry in entries or []:
        home = PurePosixPath(entry.paths[0].rstrip("/"))
        expected = snake_case(entry.name)
        is_file = home.suffix == ".py"
        if (home.stem if is_file else home.name) != expected:
            named = f"{expected}.py" if is_file else f"{expected}/"
            what = f'the home of "{entry.name}" must be named {named}'
            yield Violation("pattern", str(home), what)


def find_folders(tree: Tree) -> Iterator[Violation]:
    seen: set[str] = set()
    for path in tree.files("src"):
        parts = PurePosixPath(path).parts[1:-1]
        for end in range(1, len(parts) + 1):
            folder = "src/" + "/".join(parts[:end])
            if folder not in seen:
                seen.add(folder)
                if not FOLDER.match(parts[end - 1]):
                    what = "a folder under src is one lower-case word, or two joined by _"
                    yield Violation("pattern", folder, what)


def holds_class(module: ast.Module, name: str) -> bool:
    return any(isinstance(n, ast.ClassDef) and n.name == name for n in ast.walk(module))


def find_ports_and_adapters(tree: Tree) -> Iterator[Violation]:
    for path in tree.files(PORTS, ".py"):
        stem = PurePosixPath(path).stem
        if stem in ("__init__", "faults") or "/" in path.removeprefix(PORTS + "/"):
            continue
        module_ast = tree.parse(path)
        # Chapter 08 names the two independently implemented contracts in this port.
        required = (
            ("RemoteServerProbe", "RemoteToolCaller")
            if stem == "remote_server_port"
            else (camel_case(stem),)
        )
        if not stem.endswith("_port") or not all(
            holds_class(module_ast, name) for name in required
        ):
            module = stem.removesuffix("_port")
            yield Violation(
                "pattern",
                path,
                f"a port is a file <module>_port.py holding <Module>Port: {module}_port.py "
                f"holding {camel_case(module)}Port",
            )
    for path in tree.files(POSTGRES, ".py"):
        stem = PurePosixPath(path).stem
        if stem.startswith("postgres_") and not holds_class(tree.parse(path), camel_case(stem)):
            yield Violation("pattern", path, f"{stem}.py does not hold {camel_case(stem)}")


def reads_environment(node: ast.AST) -> bool:
    if isinstance(node, ast.Attribute) and node.attr in ("environ", "getenv", "environb"):
        return isinstance(node.value, ast.Name) and node.value.id == "os"
    if isinstance(node, ast.ImportFrom) and node.module == "os":
        return any(alias.name in ("environ", "getenv", "environb") for alias in node.names)
    return False


def setting_names(module: ast.Module) -> Iterator[tuple[str, int]]:
    """Each whole string that names a setting: one word of letters, digits and `_` after `MC_`.
    A part of an f-string is not a whole name, and `MC_` alone is the prefix."""
    parents = map_parents(module)
    for node in ast.walk(module):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if not isinstance(parents.get(node), ast.JoinedStr) and SETTING_LIKE.match(node.value):
                yield node.value, node.lineno


def find_settings(tree: Tree, paths: list[str]) -> Iterator[Violation]:
    for path in paths:
        module = tree.parse(path)
        for text, line in setting_names(module):
            if not SETTING.match(text):
                yield Violation(
                    "pattern", path, f'the setting "{text}" is not MC_ and upper-case words', line
                )
        if path.startswith(BOOTSTRAP + "/"):
            continue
        lines = sorted({n.lineno for n in ast.walk(module) if reads_environment(n)})
        for line in lines:
            yield Violation("pattern", path, "a setting is read outside bootstrap/", line)


def workflow_type(node: ast.AST) -> tuple[str, int] | None:
    """The `name` given to `workflow.defn(...)`, with its line, or None."""
    if not isinstance(node, ast.Call):
        return None
    function = node.func
    # Only `workflow.defn`: an activity's name (`activity.defn`) is not a workflow type.
    if not (
        isinstance(function, ast.Attribute)
        and function.attr == "defn"
        and isinstance(function.value, ast.Name)
        and function.value.id == "workflow"
    ):
        return None
    for keyword in node.keywords:
        if keyword.arg == "name" and isinstance(keyword.value, ast.Constant):
            return str(keyword.value.value), node.lineno
    return None


def find_workflow_types(tree: Tree, paths: list[str]) -> Iterator[Violation]:
    for path in paths:
        for node in ast.walk(tree.parse(path)):
            found = workflow_type(node)
            if found and not WORKFLOW_TYPE.match(found[0]):
                forms = "mc.<what>.v<n> or mc.<what>.<kind>.v<n>"
                what = f'the workflow type "{found[0]}" is not {forms}'
                yield Violation("pattern", path, what, found[1])


def find_acceptance_names(tree: Tree) -> Iterator[Violation]:
    for path in tree.files("tests/acceptance", ".py"):
        name = PurePosixPath(path).name
        if path.count("/") == 2 and name.startswith("test") and not ACCEPTANCE_FILE.match(name):
            what = "an acceptance file is test_ and its specification's key, - written _"
            yield Violation("pattern", path, what)


def find_patterns(tree: Tree, entries: list[Entry] | None) -> Iterator[Violation]:
    paths = tree.files("src", ".py")
    yield from find_homes(entries)
    yield from find_folders(tree)
    yield from find_ports_and_adapters(tree)
    yield from find_settings(tree, paths)
    yield from find_workflow_types(tree, paths)
    yield from find_acceptance_names(tree)


# ------------------------------------------------------------------------------------- module


def covers(entry_path: str, path: str) -> bool:
    return path == entry_path.rstrip("/") or path.startswith(entry_path.rstrip("/") + "/")


def needs_entry(path: str) -> bool:
    name = PurePosixPath(path).name
    if name in ("__init__.py", "py.typed"):
        return False
    return not any(covers(exempt, path) for exempt in NEEDS_NO_ENTRY)


def find_modules(tree: Tree, entries: list[Entry] | None) -> Iterator[Violation]:
    if entries is None:
        return
    for entry in entries:
        for path in entry.paths:
            if not tree.exists(path.rstrip("/")):
                yield Violation("module", MODULES, f"{entry.name}: {path} does not exist")
        home = PurePosixPath(entry.paths[0]).parts
        first = home[2] if home[:2] == ("src", "mission_control") and len(home) > 2 else ""
        if entry.layer != first:
            yield Violation(
                "module", MODULES, f'{entry.name}: layer "{entry.layer}" is not {first}, the first '
                "folder of its home",
            )  # fmt: skip
    for path in tree.files(SOURCE):
        if not needs_entry(path):
            continue
        owners = [entry.name for entry in entries if any(covers(p, path) for p in entry.paths)]
        if not owners:
            yield Violation("module", path, f"covered by no entry of {MODULES}")
        elif len(owners) > 1:
            yield Violation("module", path, f"covered by two entries, {owners[0]} and {owners[1]}")


# --------------------------------------------------------------------------------------- test


def find_tests(tree: Tree) -> Iterator[Violation]:
    for path in tree.files(suffix=".py"):
        pure = PurePosixPath(path)
        if not TEST_FILE.match(pure.name):
            continue
        if pure.parts[0] != "tests" or len(pure.parts) < 3 or pure.parts[1] not in TEST_FOLDERS:
            yield Violation("test", path, "a test file outside the five folders of tests/")
        elif pure.parts[1] == "checks" and not begins_with_defect(tree.read_text(path)):
            yield Violation("test", path, "a check whose first line is not its Defect: line")


def begins_with_defect(text: str) -> bool:
    first = next((line for line in text.splitlines() if line.strip()), "")
    return first.lstrip().lstrip("\"'#").lstrip().startswith("Defect:")


# --------------------------------------------------------------------------------- operations


def read_operation_names(tree: Tree) -> tuple[set[str], dict[str, str]]:
    """The current operation names and each old name with its name now; empty where the tree
    holds neither file (a planted tree of another rule)."""
    current: set[str] = set()
    if tree.exists(SNAPSHOT):
        entries = json.loads(tree.read_text(SNAPSHOT)).get("entries", {})
        if not isinstance(entries, dict):
            raise EnforcerError(f"{SNAPSHOT}: entries is not an object")
        current = set(entries)
    renamed: dict[str, str] = {}
    if tree.exists(RETIRED_OPERATIONS):
        rows = tree.read_toml(RETIRED_OPERATIONS).get("renamed", [])
        if not isinstance(rows, list):
            raise EnforcerError(f"{RETIRED_OPERATIONS}: [[renamed]] is not an array of tables")
        for row in rows:
            old, new = row.get("old"), row.get("new")
            if not isinstance(old, str) or not isinstance(new, str):
                raise EnforcerError(f'{RETIRED_OPERATIONS}: a row lacks "old" or "new"')
            renamed[old] = new
    return current, renamed


def judge_operation_string(text: str, current: set[str], renamed: dict[str, str]) -> str | None:
    """What a string spelling an operation's name says, or None when it names none."""
    if text in ORDINARY_WORDS:
        return None
    if text in current:
        return f'"{text}" spells an operation\'s name outside its spec: read it from the spec'
    if text in renamed and "_" in text:
        return f'"{text}" is an old operation name; it is now "{renamed[text]}"'
    return None


def find_operations(tree: Tree) -> Iterator[Violation]:
    current, renamed = read_operation_names(tree)
    if not current and not renamed:
        return
    for name in sorted(current & set(renamed)):
        yield Violation("operations", SNAPSHOT, f'the operation "{name}" has an old name')
    for path in tree.files(SOURCE, ".py"):
        if SPEC_FILE.match(path) or path.startswith(NAME_HOMES):
            continue
        for node in ast.walk(tree.parse(path)):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                wrong = judge_operation_string(node.value, current, renamed)
                if wrong:
                    yield Violation("operations", path, wrong, node.lineno)
    for path in tree.files("packages", ".sql"):
        if not path.startswith(CONTRACT_SQL) or path == SCOPED_PERSON_LIST:
            continue
        lines = tree.read_text(path).splitlines()
        for number, line in enumerate(lines, start=1):
            for literal in SQL_STRING.findall(line.split("--", 1)[0]):
                wrong = judge_operation_string(literal, current, renamed)
                if wrong:
                    yield Violation("operations", path, wrong, number)


def find_violations(context: Context) -> Iterator[Violation]:
    tree = Tree(context)
    entries = read_entries(tree)
    yield from find_unique(tree)
    yield from find_retired(tree)
    yield from find_patterns(tree, entries)
    yield from find_modules(tree, entries)
    yield from find_tests(tree)
    yield from find_operations(tree)


if __name__ == "__main__":
    sys.exit(run_enforcer(ENFORCER, RULES, find_violations))
