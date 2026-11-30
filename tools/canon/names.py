"""The name rule, `canon.name` (00, A1), and what the canon's tooling shares (00, 7.1).

    from names import code_spelling, load_canon, declared_names, check_names, name_rule

The rule reads the names code declares in three places, and nothing else: the SQL files of the
contract package, the module-level `Literal` aliases and `StrEnum` classes under
`src/mission_control/domain/`, and the operation registry's snapshot `.generated/registry.json`. It
holds each of six classes to one family of `canon/`, in code spelling. It parses Python with `ast`
and never imports a file it reads; it reads SQL and JSON as text (00, 7.1, invariant 3).

What the rest of `tools/canon/` and `tools/search/` share is here too: the types of 7.1, the one
refusal (`Refusal`, exit 1) and the one "could not read" (`CanonUnreadable`, exit 2), the twelve
file names of `canon/` (`COPIED`, `MADE`, `FILES`), the one reader of a canon YAML file
(`read_yaml`), and the one writer of a TOML string (`toml_string`).

`tools/canon/` is a folder of modules, not a package: an entry script puts this folder on
`sys.path`. It imports nothing under `src/` or `packages/`. PyYAML is imported only inside the
functions that read YAML, so a module that needs only the shared types (`why.py`) runs on the
standard library.
"""

from __future__ import annotations

import ast
import json
import re
import sys
import tomllib
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

NameClass = Literal[
    "table", "function", "read", "field", "member", "event type", "operation", "refusal code"
]


@dataclass(frozen=True)
class Declared:
    """A name code gives a thing of one of the classes of A1, where it declares it."""

    name_class: NameClass
    name: str  # exactly as the code writes it
    path: str  # relative to the root
    line: int | None  # None for the registry's snapshot
    owner: str | None  # a field's table, or "<operation> request" / "<operation> reply"; else None


@dataclass(frozen=True)
class Violation:
    """One line of the Canon enforcer, in 02's form."""

    rule: Literal["name", "source"]
    path: str
    line: int | None
    what: str

    def text(self) -> str:
        where = self.path if self.line is None else f"{self.path}:{self.line}"
        return f"canon.{self.rule}: {where}: {self.what}"


class CanonUnreadable(Exception):
    """A file a rule or a command needs is missing or does not parse: it exits 2.

    Its message is the whole line it prints, in 02's form."""


class Refusal(Exception):
    """A generator, the pull or `./dev why` refused its input: it writes nothing and exits 1 with
    these lines."""

    def __init__(self, lines: list[str]) -> None:
        super().__init__("\n".join(lines))
        self.lines = lines


# The twelve files of canon/ (00, 5.2; C-1): the nine family files and the object names, copied
# from the research workspace, and the two the pull makes from the cards and the naming conventions.
COPIED = (
    "glossary.yaml", "fields.yaml", "state-machines.yaml", "procedures.yaml", "modules.yaml",
    "closed-sets.yaml", "events.yaml", "operations.yaml", "data.yaml", "objects.map.yaml",
)  # fmt: skip
MADE = ("cards.yaml", "retired.yaml")
FILES = COPIED + MADE

_BRACKETED = re.compile(r"\s*\([^()]*\)")


def code_spelling(name: str) -> str:
    """A canon name as code writes it (A1, step 1): every part in brackets dropped with the space
    before it, the ends stripped, lower case, and each space and hyphen written `_`.

    "data class" is `data_class`, "Blob (row)" is `blob`, "unit attempt (start and liveness)" is
    `unit_attempt`. Pure."""
    previous = None
    while previous != name:  # brackets inside brackets, innermost first
        previous, name = name, _BRACKETED.sub("", name)
    return name.strip().lower().replace(" ", "_").replace("-", "_")


# ---------------------------------------------------------------------------------------------
# What the tooling shares: reading a file, writing TOML
# ---------------------------------------------------------------------------------------------


def join_lines(message: object) -> str:
    """A message on one line: every run of white space, newlines among them, written one space."""
    return " ".join(str(message).split())


def read_file(root: Path, path: str, rule: str) -> str:
    """The text of the file `path` under `root`. Raises CanonUnreadable, `<rule>: <path>: missing`
    or `<rule>: <path>: does not parse: <the reason>`."""
    try:
        return (root / path).read_text(encoding="utf-8")
    except FileNotFoundError as error:
        raise CanonUnreadable(f"{rule}: {path}: missing") from error
    except (OSError, UnicodeDecodeError) as error:
        message = f"{rule}: {path}: does not parse: {join_lines(error)}"
        raise CanonUnreadable(message) from error


def read_yaml(file: Path, shown: str, rule: str, missing: str = "missing") -> Any:
    """The document of one YAML file, as the safe loader gives it (libyaml's where present).

    `shown` is the path the line prints. Raises CanonUnreadable, `<rule>: <shown>: <missing>` or
    `<rule>: <shown>: does not parse: <the parser's message, on one line>`."""
    import yaml

    if not file.is_file():
        raise CanonUnreadable(f"{rule}: {shown}: {missing}")
    loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
    try:
        return yaml.load(file.read_bytes(), Loader=loader)  # noqa: S506 (a safe loader)
    except (OSError, yaml.YAMLError) as error:
        message = f"{rule}: {shown}: does not parse: {join_lines(error)}"
        raise CanonUnreadable(message) from error


def read_yaml_list(
    file: Path, shown: str, rule: str, key: str, missing: str = "missing"
) -> list[Any]:
    """The list under the top key `key` of one YAML file (`entries` of a family file). Raises
    CanonUnreadable as `read_yaml` does, and `<rule>: <shown>: does not parse: it has no list
    <key>` where the file has no such list."""
    return take_list(read_yaml(file, shown, rule, missing), key, shown, rule)


def take_list(document: Any, key: str, shown: str, rule: str) -> list[Any]:
    """The list under the top key `key` of a YAML document `read_yaml` gave; CanonUnreadable,
    `<rule>: <shown>: does not parse: it has no list <key>`, where it has none."""
    items = document.get(key) if isinstance(document, dict) else None
    if not isinstance(items, list):
        raise CanonUnreadable(f"{rule}: {shown}: does not parse: it has no list {key}")
    return items


def toml_string(value: str) -> str:
    """A TOML basic string."""
    escaped = []
    for char in value:
        if char == "\\":
            escaped.append("\\\\")
        elif char == '"':
            escaped.append('\\"')
        elif char == "\n":
            escaped.append("\\n")
        elif char == "\t":
            escaped.append("\\t")
        elif char == "\r":
            escaped.append("\\r")
        elif ord(char) < 0x20 or ord(char) == 0x7F:
            escaped.append(f"\\u{ord(char):04x}")
        else:
            escaped.append(char)
    return '"' + "".join(escaped) + '"'


def find_key_lines(text: str, table: str, key: str) -> list[int]:
    """For each `[[<table>]]` of a TOML text, in order, the line of its `key` (else of its header),
    for a line that names where an entry stands."""
    header = re.compile(rf"\s*\[\[\s*{re.escape(table)}\s*\]\]")
    keyed = re.compile(rf"\s*{re.escape(key)}\s*=")
    found: list[int] = []
    in_table = False
    for number, line in enumerate(text.splitlines(), start=1):
        if header.match(line):
            found.append(number)
            in_table = True
        elif line.lstrip().startswith("["):
            in_table = False
        elif in_table and keyed.match(line):
            found[-1] = number
            in_table = False
    return found


# ---------------------------------------------------------------------------------------------
# Step 1: the canon
# ---------------------------------------------------------------------------------------------

# The rule needs the ten copied files in place and parsed, and reads names from seven of them
# (00, 5.3); it reads neither `cards.yaml` nor `retired.yaml`.
OBJECTS_FILE = "objects.map.yaml"
FAMILY_FILES = tuple(name for name in COPIED if name != OBJECTS_FILE)


@dataclass(frozen=True)
class Canon:
    """The files of `canon/`, as A1 step 1 reads them. Every key and every value of a set is a code
    spelling, but the values of `spelled`, `field_spelled` and `object_written`, which are the
    canon's own words, for the lines a failure prints."""

    tables: frozenset[str]
    functions: frozenset[str]
    reads: frozenset[str]
    fields: dict[str, frozenset[str]]  # object, in code spelling -> its fields, in code spelling
    objects: dict[str, str]  # any written object name, in code spelling -> the kept object
    members: frozenset[str]  # every member of a closed set and every state of a machine
    events: frozenset[str]
    operations: frozenset[str]
    codes: frozenset[str]  # every member of a closed set, upper-cased
    # Another spelling, in code spelling -> the canon's name.
    spelled: dict[NameClass, dict[str, str]]
    # For a field, `spelled` within its object: object -> another spelling -> the canon's name.
    field_spelled: dict[str, dict[str, str]]
    # A kept object, in code spelling -> the object as the canon writes it, for a printed line.
    object_written: dict[str, str]


def _read_canon_file(canon_dir: Path, name: str, key: str) -> list[dict[str, Any]]:
    """The list under `key` of one canon file, its non-mapping items left out. Raises
    CanonUnreadable when the file is missing, does not parse, or has no such list."""
    missing = "missing; run ./dev canon pull"
    items = read_yaml_list(canon_dir / name, f"canon/{name}", "canon.name", key, missing)
    return [item for item in items if isinstance(item, dict)]


def _strings(value: object) -> list[str]:
    """The strings of a cell that holds a string or a list of them; nothing else is read."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [item for item in value if isinstance(item, str)]
    return []


def _member_names(value: object) -> list[str]:
    """A set's members or a machine's states: each a string, or the `name` of a mapping."""
    names: list[str] = []
    for item in value if isinstance(value, list) else []:
        if isinstance(item, str):
            names.append(item)
        elif isinstance(item, dict) and isinstance(item.get("name"), str):
            names.append(item["name"])
    return names


def _spelled(entries: list[dict[str, Any]], held: frozenset[str]) -> dict[str, str]:
    """For each entry, the code spelling of each `also_written` value that is not itself a name of
    the family, mapped to the entry's name as the canon writes it (A1, step 1). The first entry
    of the file wins where two map one spelling."""
    spelled: dict[str, str] = {}
    for entry in entries:
        name = entry.get("name")
        if not isinstance(name, str):
            continue
        for other in _strings(entry.get("also_written")):
            spelling = code_spelling(other)
            if spelling and spelling not in held:
                spelled.setdefault(spelling, name)
    return spelled


def _wholly_bracketed(name: str) -> bool:
    return not code_spelling(name)


def load_canon(canon_dir: Path) -> Canon:
    """Read the ten canon files of `canon_dir` (A1, step 1). Raises CanonUnreadable, whose message
    is the one line the rule prints, when the folder or a file is missing or a file does not
    parse."""
    if not canon_dir.is_dir():
        raise CanonUnreadable("canon.name: canon/: missing; run ./dev canon pull")
    files = {name: _read_canon_file(canon_dir, name, "entries") for name in FAMILY_FILES}
    object_rows = _read_canon_file(canon_dir, OBJECTS_FILE, "objects")

    data = files["data.yaml"]

    def of_kind(kind: str) -> frozenset[str]:
        return frozenset(
            code_spelling(e["name"])
            for e in data
            if e.get("kind") == kind and isinstance(e.get("name"), str)
        )

    tables, functions, reads = of_kind("table"), of_kind("function"), of_kind("read")

    fields: dict[str, set[str]] = {}
    field_spelled: dict[str, dict[str, str]] = {}
    object_written: dict[str, str] = {}
    for entry in files["fields.yaml"]:
        obj, name = entry.get("object"), entry.get("name")
        if not isinstance(obj, str) or not isinstance(name, str) or _wholly_bracketed(name):
            continue
        key = code_spelling(obj)
        fields.setdefault(key, set()).add(code_spelling(name))
        object_written.setdefault(key, obj)
    for entry in files["fields.yaml"]:
        obj, name = entry.get("object"), entry.get("name")
        if not isinstance(obj, str) or not isinstance(name, str) or _wholly_bracketed(name):
            continue
        key = code_spelling(obj)
        for other in _strings(entry.get("also_written")):
            spelling = code_spelling(other)
            if spelling and spelling not in fields[key]:
                field_spelled.setdefault(key, {}).setdefault(spelling, name)

    # `objects`: each object of fields.yaml is itself; each written name of a row of
    # objects.map.yaml is its row's kept object. Where a written name's code spelling is already
    # an object of fields.yaml, or is a name of two rows, the first mapping stands (A1 is silent).
    objects: dict[str, str] = {key: key for key in fields}
    for row in object_rows:
        keep = row.get("keep")
        if not isinstance(keep, str):
            continue
        kept = code_spelling(keep)
        object_written[kept] = keep
        for name in [keep, *_strings(row.get("names"))]:
            objects.setdefault(code_spelling(name), kept)

    set_members = frozenset(
        code_spelling(m) for e in files["closed-sets.yaml"] for m in _member_names(e.get("members"))
    )
    states = frozenset(
        code_spelling(state)
        for entry in files["state-machines.yaml"]
        for state in _member_names(entry.get("states"))
    )

    def names_of(entries: list[dict[str, Any]]) -> frozenset[str]:
        return frozenset(
            code_spelling(e["name"]) for e in entries if isinstance(e.get("name"), str)
        )

    events = names_of(files["events.yaml"])
    operations = names_of(files["operations.yaml"])
    table_entries = [e for e in data if e.get("kind") == "table"]
    function_entries = [e for e in data if e.get("kind") == "function"]
    read_entries = [e for e in data if e.get("kind") == "read"]
    held_data = tables | functions | reads
    return Canon(
        tables=tables,
        functions=functions,
        reads=reads,
        fields={key: frozenset(value) for key, value in fields.items()},
        objects=objects,
        members=set_members | states,
        events=events,
        operations=operations,
        codes=frozenset(m.upper() for m in set_members),
        spelled={
            "table": _spelled(table_entries, held_data),
            "function": _spelled(function_entries, held_data),
            "read": _spelled(read_entries, held_data),
            "event type": _spelled(files["events.yaml"], events),
            "operation": _spelled(files["operations.yaml"], operations),
        },
        field_spelled=field_spelled,
        object_written=object_written,
    )


# ---------------------------------------------------------------------------------------------
# Steps 2 to 5: the declared names
# ---------------------------------------------------------------------------------------------

CONTRACT = "packages/mission-control-db-contract"
DOMAIN = "src/mission_control/domain"
SNAPSHOT = ".generated/registry.json"
WAITING_LIST = "tools/quality/waiting.toml"
STAND_INS = "tools/quality/stand-ins.toml"
# The row of `tools/quality/stand-ins.toml` that lets the rule run without the registry's snapshot
# until MCB-3 commits the first one (MCB-4, "Then complete"). Its `name` is matched exactly.
SNAPSHOT_STANDIN = "canon.name without the registry's snapshot"


def _covered(path: str, waiting: frozenset[str]) -> bool:
    """True when the waiting list covers `path` (A1, step 2), or when it lies under
    `tests/enforcers/`. An entry covers its own path and every path under it, as
    `waiting.Entry.covers` says: here as the path and each folder above it."""
    parts = path.split("/")
    if parts[:2] == ["tests", "enforcers"]:
        return True
    return any("/".join(parts[:i]) in waiting for i in range(1, len(parts) + 1))


def _read_text(root: Path, path: str) -> str:
    return read_file(root, path, "canon.name")


# --- Place one: the SQL of the contract package ------------------------------------------------


def _blank_comments(sql: str) -> str:
    """The text with each comment (`--` to the end of the line, and `/* */`) written as spaces,
    newlines kept, so that offsets and line numbers stand. A quoted literal is kept whole."""
    out: list[str] = []
    i, n = 0, len(sql)
    while i < n:
        char = sql[i]
        if char == "'":
            end = i + 1
            while end < n:
                if sql[end] == "'":
                    if end + 1 < n and sql[end + 1] == "'":
                        end += 2
                        continue
                    break
                end += 1
            out.append(sql[i : end + 1])
            i = end + 1
        elif sql.startswith("--", i):
            end = sql.find("\n", i)
            end = n if end == -1 else end
            out.append(" " * (end - i))
            i = end
        elif sql.startswith("/*", i):
            end = sql.find("*/", i + 2)
            end = n if end == -1 else end + 2
            out.append(re.sub(r"[^\n]", " ", sql[i:end]))
            i = end
        else:
            out.append(char)
            i += 1
    return "".join(out)


def _skip_literal(text: str, i: int) -> int:
    """The offset after the quoted literal that starts at `i`."""
    i += 1
    while i < len(text):
        if text[i] == "'":
            if i + 1 < len(text) and text[i + 1] == "'":
                i += 2
                continue
            return i + 1
        i += 1
    return i


def _closing(text: str, opening: int) -> int:
    """The offset of the bracket that closes the one at `opening`, literals skipped; the end of
    the text when it is not closed."""
    depth, i = 0, opening
    while i < len(text):
        char = text[i]
        if char == "'":
            i = _skip_literal(text, i)
            continue
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return len(text)


def _split_items(text: str, start: int, end: int) -> list[tuple[int, str]]:
    """The items of text[start:end], split at the commas outside brackets and literals, each with
    the offset of its first character that is not white space."""
    items: list[tuple[int, str]] = []
    depth, i, begin = 0, start, start

    def add(stop: int) -> None:
        raw = text[begin:stop]
        stripped = raw.lstrip()
        if stripped.strip():
            items.append((begin + len(raw) - len(stripped), stripped.rstrip()))

    while i < end:
        char = text[i]
        if char == "'":
            i = _skip_literal(text, i)
            continue
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        elif char == "," and depth == 0:
            add(i)
            begin = i + 1
        i += 1
    add(end)
    return items


def _line(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


_IDENT = r'"?([A-Za-z_][A-Za-z0-9_$]*)"?'
_SCHEMA = r'(?:"?mission_control"?\s*\.\s*)?'
_CREATE_TABLE = re.compile(
    rf"\bCREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?{_SCHEMA}{_IDENT}\s*\(", re.IGNORECASE
)
_CREATE_FUNCTION = re.compile(
    rf"\bCREATE\s+(?:OR\s+REPLACE\s+)?FUNCTION\s+{_SCHEMA}{_IDENT}\s*\(", re.IGNORECASE
)
_NOT_A_COLUMN = re.compile(
    r"(?:CONSTRAINT|PRIMARY\s+KEY|UNIQUE|CHECK|FOREIGN\s+KEY|EXCLUDE|LIKE)\b", re.IGNORECASE
)
_FIRST_WORD = re.compile(_IDENT)
_CHECK = re.compile(r"\bCHECK\s*\(", re.IGNORECASE)
_IN_LIST = re.compile(r"\bIN\s*\(", re.IGNORECASE)
_LITERAL = re.compile(r"'((?:[^']|'')*)'")
_APPEND_EVENT = re.compile(r"\bappend_event\s*\(", re.IGNORECASE)


def _table_names(path: str, sql: str) -> Iterator[Declared]:
    """A1, step 3a: each table, its columns as fields, and each quoted literal of a `CHECK (... IN
    (...))` list as a member."""
    for match in _CREATE_TABLE.finditer(sql):
        table = match.group(1)
        yield Declared("table", table, path, _line(sql, match.start(1)), None)
        opening = match.end() - 1
        for offset, item in _split_items(sql, opening + 1, _closing(sql, opening)):
            if _NOT_A_COLUMN.match(item):
                continue
            word = _FIRST_WORD.match(item)
            if word:
                yield Declared("field", word.group(1), path, _line(sql, offset), table)
    for check in _CHECK.finditer(sql):
        opening = check.end() - 1
        end = _closing(sql, opening)
        for listed in _IN_LIST.finditer(sql, opening, end):
            list_open = listed.end() - 1
            list_end = _closing(sql, list_open)
            for literal in _LITERAL.finditer(sql, list_open, list_end):
                member = literal.group(1).replace("''", "'")
                yield Declared("member", member, path, _line(sql, literal.start()), None)


def _function_names(path: str, sql: str) -> Iterator[Declared]:
    """A1, step 3b: each function, and the quoted `p_type` of each call of `append_event`."""
    for match in _CREATE_FUNCTION.finditer(sql):
        yield Declared("function", match.group(1), path, _line(sql, match.start(1)), None)
    for call in _APPEND_EVENT.finditer(sql):
        opening = call.end() - 1
        arguments = _split_items(sql, opening + 1, _closing(sql, opening))
        if len(arguments) < 3:
            continue
        offset, third = arguments[2]
        literal = _LITERAL.fullmatch(third)
        if literal:
            event = literal.group(1).replace("''", "'")
            yield Declared("event type", event, path, _line(sql, offset), None)


def _sql_names(root: Path, waiting: frozenset[str]) -> Iterator[Declared]:
    for folder in ("tables", "functions", "internal", "reads"):
        base = root / CONTRACT / folder
        if not base.is_dir():
            continue
        for file in sorted(base.glob("*.sql")):
            path = f"{CONTRACT}/{folder}/{file.name}"
            if _covered(path, waiting):
                continue
            if folder == "reads":  # 3c: the file's name is the read; nothing inside it is read
                yield Declared("read", file.stem, path, None, None)
                continue
            sql = _blank_comments(_read_text(root, path))
            yield from (_table_names if folder == "tables" else _function_names)(path, sql)


# --- Place two: the Python of the domain ---------------------------------------------------------


def _is_name(node: ast.expr, name: str) -> bool:
    return (isinstance(node, ast.Name) and node.id == name) or (
        isinstance(node, ast.Attribute) and node.attr == name
    )


def _literal_strings(node: ast.expr) -> list[ast.Constant] | None:
    """The string constants of a `Literal[...]`, nested Literals and unions of Literals flattened;
    None when the value is no Literal at all."""
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        parts = [_literal_strings(node.left), _literal_strings(node.right)]
        if all(part is None for part in parts):
            return None
        return [constant for part in parts if part for constant in part]
    if isinstance(node, ast.Subscript) and _is_name(node.value, "Union"):
        elements = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
        found = [_literal_strings(element) for element in elements]
        if all(part is None for part in found):
            return None
        return [constant for part in found if part for constant in part]
    if isinstance(node, ast.Subscript) and _is_name(node.value, "Literal"):
        elements = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
        constants: list[ast.Constant] = []
        for element in elements:
            if isinstance(element, ast.Constant) and isinstance(element.value, str):
                constants.append(element)
            else:
                constants.extend(_literal_strings(element) or [])
        return constants
    return None


def _python_names(path: str, source: str) -> Iterator[Declared]:
    """A1, step 4: the members of the module-level `Literal` aliases and `StrEnum` classes whose
    names do not begin with `_`. An import, a function's body and a class's body are not read."""
    try:
        module = ast.parse(source, filename=path)
    except SyntaxError as error:
        raise CanonUnreadable(f"canon.name: {path}: does not parse: {join_lines(error)}") from error
    for statement in module.body:
        alias: str | None = None
        value: ast.expr | None = None
        if (
            isinstance(statement, ast.Assign)
            and len(statement.targets) == 1
            and isinstance(statement.targets[0], ast.Name)
        ):
            alias, value = statement.targets[0].id, statement.value
        elif isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name):
            alias, value = statement.target.id, statement.value
        elif isinstance(statement, ast.TypeAlias) and isinstance(statement.name, ast.Name):
            alias, value = statement.name.id, statement.value
        if alias is not None and value is not None and not alias.startswith("_"):
            for constant in _literal_strings(value) or []:
                yield Declared("member", constant.value, path, constant.lineno, None)
        if (
            isinstance(statement, ast.ClassDef)
            and not statement.name.startswith("_")
            and any(_is_name(base, "StrEnum") for base in statement.bases)
        ):
            yield from _enum_members(path, statement)


def _enum_members(path: str, enum: ast.ClassDef) -> Iterator[Declared]:
    for statement in enum.body:
        target: ast.expr | None = None
        value: ast.expr | None = None
        if isinstance(statement, ast.Assign) and len(statement.targets) == 1:
            target, value = statement.targets[0], statement.value
        elif isinstance(statement, ast.AnnAssign):
            target, value = statement.target, statement.value
        if not isinstance(target, ast.Name) or value is None or target.id.startswith("_"):
            continue
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            yield Declared("member", value.value, path, value.lineno, None)
        elif isinstance(value, ast.Call) and _is_name(value.func, "auto") and not value.args:
            yield Declared("member", target.id.lower(), path, statement.lineno, None)


def _domain_names(root: Path, waiting: frozenset[str]) -> Iterator[Declared]:
    base = root / DOMAIN
    if not base.is_dir():
        return
    for file in sorted(base.rglob("*.py")):
        path = file.relative_to(root).as_posix()
        if not _covered(path, waiting):
            yield from _python_names(path, _read_text(root, path))


# --- Place three: the registry's snapshot ----------------------------------------------------


def _snapshot_names(root: Path) -> Iterator[Declared]:
    """A1, step 5: the operations, the top-level fields of each request and reply schema, and the
    refusal codes of `.generated/registry.json`."""
    file = root / SNAPSHOT
    if not file.is_file():
        raise CanonUnreadable(f"canon.name: {SNAPSHOT}: missing; run ./dev docs")
    try:
        snapshot = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise CanonUnreadable(
            f"canon.name: {SNAPSHOT}: does not parse: {join_lines(error)}"
        ) from error
    if not isinstance(snapshot, dict):
        raise CanonUnreadable(f"canon.name: {SNAPSHOT}: does not parse: it is not an object")
    entries = snapshot.get("entries", {})
    codes = snapshot.get("codes", {})
    if not isinstance(entries, dict) or not isinstance(codes, dict):
        raise CanonUnreadable(
            f"canon.name: {SNAPSHOT}: does not parse: entries and codes are not both objects"
        )
    for operation, entry in entries.items():
        yield Declared("operation", operation, SNAPSHOT, None, None)
        for key, side in (("request_schema", "request"), ("reply_schema", "reply")):
            schema = entry.get(key) if isinstance(entry, dict) else None
            properties = schema.get("properties") if isinstance(schema, dict) else None
            for field in properties if isinstance(properties, dict) else {}:
                yield Declared("field", field, SNAPSHOT, None, f"{operation} {side}")
    for code in codes:
        yield Declared("refusal code", code, SNAPSHOT, None, None)


def declared_names(root: Path, waiting: frozenset[str], *, snapshot: bool = True) -> list[Declared]:
    """A1, steps 2 to 5: every name declared in the three places, but on a path the waiting list
    covers or under `tests/enforcers/`. With `snapshot` false, the registry's snapshot is not
    read (the stand-in of `tools/quality/stand-ins.toml`). Raises CanonUnreadable."""
    declared = [*_sql_names(root, waiting), *_domain_names(root, waiting)]
    if snapshot and not _covered(SNAPSHOT, waiting):
        declared.extend(_snapshot_names(root))
    return declared


# ---------------------------------------------------------------------------------------------
# Step 6: each declared name held to its family
# ---------------------------------------------------------------------------------------------

MEMBER_FILES = "canon/closed-sets.yaml, canon/state-machines.yaml"


def _another_way(name: str, held: frozenset[str], spelled: dict[str, str]) -> str | None:
    """The canon's spelling of a name that failed, when its code spelling is held or `spelled`
    maps it (A1, step 6c): the held code spelling, or the canon's name `spelled` gives."""
    spelling = code_spelling(name)
    if spelling in held:
        return spelling
    return spelled.get(spelling)


def _held(
    declared: Declared,
    held: frozenset[str],
    spelled: dict[str, str],
    subject: str,
    failing: str,
    source: str,
) -> Violation | None:
    if declared.name in held:
        return None
    other = _another_way(declared.name, held, spelled)
    what = (
        f"{subject} is spelled another way; the canon writes {other} ({source})"
        if other is not None
        else f"{subject} {failing} ({source})"
    )
    return Violation("name", declared.path, declared.line, what)


def _check_field(
    canon: Canon, declared: Declared, unheld: dict[tuple[str, str], int | None]
) -> Violation | None:
    owner = declared.owner or ""
    obj = canon.objects.get(code_spelling(owner))
    if obj is None or obj not in canon.fields:
        unheld.setdefault((declared.path, owner), declared.line)
        return None
    written = canon.object_written.get(obj, obj)
    if declared.path == SNAPSHOT:
        subject = f"field {declared.name} of {owner}"
    else:
        subject = f"column {declared.name} of table {owner}"
    return _held(
        declared,
        canon.fields[obj],
        canon.field_spelled.get(obj, {}),
        subject,
        f"is not a field of the canon's object {written}",
        "canon/fields.yaml",
    )


def _unheld_owner(path: str, owner: str, line: int | None) -> Violation:
    if path == SNAPSHOT:
        side = "request" if owner.endswith(" request") else "reply"
        what = (
            f"the {side} type {owner} is no object of canon/fields.yaml or "
            "canon/objects.map.yaml, so its fields are not held"
        )
    else:
        what = (
            f"table {owner} is no object of canon/fields.yaml or canon/objects.map.yaml, "
            "so its columns are not held"
        )
    return Violation("name", path, line, what)


def check_names(canon: Canon, declared: list[Declared]) -> list[Violation]:
    """A1, step 6, and the order of step 7: the lines, sorted by path and line. Pure."""
    found: list[Violation] = []
    unheld: dict[tuple[str, str], int | None] = {}
    table_lines = {(d.path, d.name): d.line for d in declared if d.name_class == "table"}
    for d in declared:
        violation: Violation | None = None
        match d.name_class:
            case "table":
                violation = _held(
                    d,
                    canon.tables,
                    canon.spelled.get("table", {}),
                    f"table {d.name}",
                    "is not a table of the canon",
                    "canon/data.yaml",
                )
            case "function":
                violation = _held(
                    d,
                    canon.functions,
                    canon.spelled.get("function", {}),
                    f"function {d.name}",
                    "is not a function of the canon",
                    "canon/data.yaml",
                )
            case "read":
                violation = _held(
                    d,
                    canon.reads,
                    canon.spelled.get("read", {}),
                    f"read {d.name}",
                    "is not a read of the canon",
                    "canon/data.yaml",
                )
            case "field":
                violation = _check_field(canon, d, unheld)
            case "member":
                violation = _held(
                    d,
                    canon.members,
                    {},
                    f"member {d.name}",
                    "is not a member of a closed set or a state of a machine of the canon",
                    MEMBER_FILES,
                )
            case "event type":
                violation = _held(
                    d,
                    canon.events,
                    canon.spelled.get("event type", {}),
                    f"event type {d.name} given to append_event",
                    "is not an event of the canon",
                    "canon/events.yaml",
                )
            case "operation":
                violation = _held(
                    d,
                    canon.operations,
                    canon.spelled.get("operation", {}),
                    f"operation {d.name}",
                    "is not an operation of the canon",
                    "canon/operations.yaml",
                )
            case "refusal code":
                if d.name not in canon.codes:
                    other = code_spelling(d.name).upper()
                    what = (
                        f"refusal code {d.name} is spelled another way; the canon writes {other} "
                        "(canon/closed-sets.yaml)"
                        if other in canon.codes
                        else f"refusal code {d.name} is not a member of a closed set of the canon "
                        "(canon/closed-sets.yaml)"
                    )
                    violation = Violation("name", d.path, d.line, what)
        if violation is not None:
            found.append(violation)
    for (path, owner), line in unheld.items():
        found.append(_unheld_owner(path, owner, table_lines.get((path, owner), line)))
    return sorted(found, key=lambda v: (v.path, v.line or 0))


# ---------------------------------------------------------------------------------------------
# The rule as the enforcer runs it
# ---------------------------------------------------------------------------------------------


def _read_toml(root: Path, path: str) -> dict[str, Any] | None:
    """A data file of `tools/quality/`; None when it is missing. Raises CanonUnreadable when it
    does not parse."""
    file = root / path
    if not file.is_file():
        return None
    try:
        return tomllib.loads(file.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        raise CanonUnreadable(f"canon.name: {path}: does not parse: {join_lines(error)}") from error


def read_waiting(root: Path) -> frozenset[str]:
    """The `path` of every entry of the root's waiting list, read by the Waiting enforcer's own
    reader (`waiting.parse_list`, 02's 5.16); a missing list is an empty one. Raises
    CanonUnreadable where that reader refuses the list."""
    file = root / WAITING_LIST
    if not file.is_file():
        return frozenset()
    quality = str(Path(__file__).resolve().parents[1] / "quality")
    if quality not in sys.path:
        sys.path.append(quality)  # tools/quality is a folder of modules, not a package
    from _enforcer import EnforcerError
    from waiting import parse_list

    text = read_file(root, WAITING_LIST, "canon.name")
    try:
        entries = parse_list(text, WAITING_LIST)
    except EnforcerError as error:
        what = str(error).removeprefix(WAITING_LIST).removeprefix(":").strip()
        raise CanonUnreadable(f"canon.name: {WAITING_LIST}: {what}") from error
    return frozenset(entry.path for entry in entries)


def _snapshot_stood_in(root: Path) -> bool:
    data = _read_toml(root, STAND_INS)
    rows = data.get("standin", []) if data is not None else []
    return isinstance(rows, list) and any(
        isinstance(row, dict) and row.get("name") == SNAPSHOT_STANDIN for row in rows
    )


def name_rule(root: Path) -> tuple[list[Violation], list[str]]:
    """The rule `canon.name` on a root: its lines, and the notes for standard error.

    Raises CanonUnreadable, whose message is the whole line, where A1 exits 2. While the
    registry's snapshot is missing and the root's `tools/quality/stand-ins.toml` holds the row
    SNAPSHOT_STANDIN, the rule reads its two other places and notes that the snapshot's names are
    not read yet, in place of A1 step 5's exit 2 (MCB-4; MCB-3 removes the row)."""
    canon = load_canon(root / "canon")
    waiting = read_waiting(root)
    notes: list[str] = []
    snapshot = True
    if not (root / SNAPSHOT).is_file() and _snapshot_stood_in(root):
        snapshot = False
        notes.append(
            f"canon.name: {SNAPSHOT}: missing; the operations, the refusal codes and the fields "
            f"of the request and reply types are not read yet ({STAND_INS}: {SNAPSHOT_STANDIN})"
        )
    return check_names(canon, declared_names(root, waiting, snapshot=snapshot)), notes
