"""The sources of a schema version, read and held to `declarations.toml` (specification 02, 8
and 5.13).

A package root holds `tables/`, `functions/`, `internal/`, `reads/` and `declarations.toml`. Each
file is one thing, named for it. This module reads them, refuses a declaration that disagrees with
its file, and orders the tables so that a referenced table comes first, then by name.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from mission_control_db_contract.errors import ContractError

LOGINS = (
    "mc_api",
    "mc_decider",
    "mc_unit",
    "mc_dispatcher",
    "mc_views",
    "mc_drainer",
    "mc_ingress",
    "mc_exit",
)
OWNING_ROLES = ("mc_owner", "mc_installation")
# The roles of a tenant table's policy tenant_isolation (01, section 8).
TENANT_POLICY_ROLES = ("mc_owner", *LOGINS)
WRITE_VERBS = ("insert", "update", "delete")
SOURCE_FOLDERS = ("tables", "functions", "internal", "reads")

CREATE_TABLE = re.compile(r"CREATE TABLE mission_control\.(\w+)\s*\((.*?)\n\);", re.DOTALL)
CREATE_FUNCTION = re.compile(r"CREATE FUNCTION mission_control\.(\w+)\s*\(", re.IGNORECASE)
REFERENCES = re.compile(r"REFERENCES mission_control\.(\w+)", re.IGNORECASE)
PARAMETERS = re.compile(r"^-- parameters:\s*(.*)$", re.MULTILINE)
VERSION_LINE = re.compile(r"^(\s*RETURN ')(\d+\.\d+\.\d+)(';)\s*$", re.MULTILINE)
CONSTRAINT_WORDS = {"PRIMARY", "UNIQUE", "CHECK", "FOREIGN", "CONSTRAINT", "EXCLUDE"}
DEFINER = re.compile(r"\bSECURITY DEFINER\b", re.IGNORECASE)
SEARCH_PATH = re.compile(r"SET search_path = mission_control, pg_temp", re.IGNORECASE)


@dataclass(frozen=True)
class Table:
    name: str
    path: str
    text: str
    columns: tuple[str, ...]
    references: frozenset[str]
    scope: str


@dataclass(frozen=True)
class Function:
    name: str
    path: str
    text: str
    scope: str
    internal: bool
    logins: tuple[str, ...]
    reads: tuple[str, ...]
    writes: dict[str, tuple[str, ...]]


@dataclass(frozen=True)
class Read:
    name: str
    path: str
    text: str
    parameters: tuple[tuple[str, str], ...]
    logins: tuple[str, ...]
    tables: tuple[str, ...]


@dataclass(frozen=True)
class Sources:
    root: Path
    tables: tuple[Table, ...]
    functions: tuple[Function, ...]
    reads: tuple[Read, ...]
    files: tuple[str, ...] = field(default=())

    def function(self, name: str) -> Function:
        return next(f for f in self.functions if f.name == name)


def read_columns(body: str) -> tuple[str, ...]:
    """The column names of a CREATE TABLE's body: the first word of each line that is not a key."""
    columns = []
    for line in body.splitlines():
        words = line.strip().split()
        if not words or words[0].startswith("--") or words[0].upper() in CONSTRAINT_WORDS:
            continue
        columns.append(words[0].strip('"'))
    return tuple(columns)


def _read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


def _read_list(entry: dict[str, object], key: str, where: str) -> tuple[str, ...]:
    value = entry.get(key, [])
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ContractError(f"declarations.toml: {where}: {key} must be a list of strings")
    return tuple(value)


def _read_scope(entry: dict[str, object], where: str) -> str:
    scope = entry.get("scope")
    if scope not in ("tenant", "installation"):
        raise ContractError(f'declarations.toml: {where}: scope must be "tenant" or "installation"')
    reason = entry.get("reason", "")
    if scope == "installation" and not reason:
        raise ContractError(f'declarations.toml: {where}: scope "installation" with no reason')
    return str(scope)


def _check_logins(logins: tuple[str, ...], where: str) -> None:
    for login in logins:
        if login not in LOGINS:
            raise ContractError(
                f"declarations.toml: {where}: {login} is not one of the eight logins"
            )


def order_tables(tables: list[Table]) -> tuple[Table, ...]:
    """A referenced table first, then name order: the order of schema.sql (02, 8, the install)."""
    by_name = {t.name: t for t in tables}
    done: list[Table] = []
    placed: set[str] = set()
    visiting: set[str] = set()

    def place(table: Table) -> None:
        if table.name in placed:
            return
        if table.name in visiting:
            raise ContractError(f"tables/{table.name}.sql: a cycle of foreign keys through it")
        visiting.add(table.name)
        for referenced in sorted(table.references):
            if referenced == table.name:
                continue
            if referenced not in by_name:
                raise ContractError(
                    f"{table.path}: references mission_control.{referenced}, no table"
                )
            place(by_name[referenced])
        visiting.discard(table.name)
        placed.add(table.name)
        done.append(table)

    for table in sorted(tables, key=lambda t: t.name):
        place(table)
    return tuple(done)


def read_sources(root: Path) -> Sources:
    """Read a package root, refusing what 5.13 refuses, with the prefix the caller adds."""
    declarations_path = root / "declarations.toml"
    if not declarations_path.is_file():
        raise ContractError(f"{root}: no declarations.toml")
    try:
        declarations = tomllib.loads(_read_text(declarations_path))
    except tomllib.TOMLDecodeError as error:
        raise ContractError(f"declarations.toml does not parse: {error}") from error
    declared_tables: dict[str, dict[str, object]] = declarations.get("table", {})
    declared_functions: dict[str, dict[str, object]] = declarations.get("function", {})
    declared_reads: dict[str, dict[str, object]] = declarations.get("read", {})
    files = ["declarations.toml"]

    tables: list[Table] = []
    for path in sorted((root / "tables").glob("*.sql")):
        text = _read_text(path)
        relative = f"tables/{path.name}"
        files.append(relative)
        matches = CREATE_TABLE.findall(text)
        if len(matches) != 1 or matches[0][0] != path.stem:
            raise ContractError(
                f"{relative}: must hold one CREATE TABLE mission_control.{path.stem}"
            )
        where = f"[table.{path.stem}]"
        if path.stem not in declared_tables:
            raise ContractError(f"declarations.toml: no {where} for {relative}")
        scope = _read_scope(declared_tables[path.stem], where)
        columns = read_columns(matches[0][1])
        has_tenant = "tenant_id" in columns or path.stem == "tenant"
        if scope == "tenant" and not has_tenant:
            raise ContractError(
                f'declarations.toml: {where}: scope "tenant" and {relative} has no tenant_id column'
            )
        if scope == "installation" and "tenant_id" in columns:
            raise ContractError(
                f'declarations.toml: {where}: scope "installation" and {relative} '
                "has a tenant_id column"
            )
        found_references: set[str] = set(REFERENCES.findall(matches[0][1]))
        if scope == "tenant" and path.stem != "tenant":
            found_references.add("tenant")  # the generated tenant foreign key (01, section 8)
        references = frozenset(found_references)
        tables.append(Table(path.stem, relative, text, columns, references, scope))
    missing = sorted(set(declared_tables) - {t.name for t in tables})
    if missing:
        raise ContractError(
            f"declarations.toml: [table.{missing[0]}] has no file tables/{missing[0]}.sql"
        )
    table_names = {t.name for t in tables}

    functions: list[Function] = []
    for folder in ("internal", "functions"):
        for path in sorted((root / folder).glob("*.sql")):
            text = _read_text(path)
            relative = f"{folder}/{path.name}"
            files.append(relative)
            names = CREATE_FUNCTION.findall(text)
            if names != [path.stem]:
                raise ContractError(
                    f"{relative}: must hold one CREATE FUNCTION mission_control.{path.stem}"
                )
            if not DEFINER.search(text) or not SEARCH_PATH.search(text):
                raise ContractError(
                    f"{relative}: must be SECURITY DEFINER "
                    "with SET search_path = mission_control, pg_temp"
                )
            where = f"[function.{path.stem}]"
            entry = declared_functions.get(path.stem)
            if entry is None:
                raise ContractError(f"declarations.toml: no {where} for {relative}")
            scope = _read_scope(entry, where)
            logins = _read_list(entry, "logins", where)
            _check_logins(logins, where)
            if folder == "internal" and logins:
                raise ContractError(
                    f"declarations.toml: {where}: an internal function is granted no login"
                )
            reads = _read_list(entry, "reads", where)
            raw_writes = entry.get("writes", {})
            if not isinstance(raw_writes, dict):
                raise ContractError(f"declarations.toml: {where}: writes must be a table")
            writes = {t: _read_list(raw_writes, t, where) for t in raw_writes}
            if scope == "installation":
                for table in (*reads, *writes):
                    if table not in table_names:
                        raise ContractError(f"declarations.toml: {where}: {table} is no table")
                for verbs in writes.values():
                    for verb in verbs:
                        if verb not in WRITE_VERBS:
                            raise ContractError(
                                f"declarations.toml: {where}: {verb} is not a write"
                            )
            functions.append(Function(
                path.stem, relative, text, scope, folder == "internal", logins, reads, writes,
            ))  # fmt: skip
    missing = sorted(set(declared_functions) - {f.name for f in functions})
    if missing:
        raise ContractError(f"declarations.toml: [function.{missing[0]}] has no file")

    reads_found: list[Read] = []
    for path in sorted((root / "reads").glob("*.sql")):
        text = _read_text(path)
        relative = f"reads/{path.name}"
        files.append(relative)
        where = f"[read.{path.stem}]"
        entry = declared_reads.get(path.stem)
        if entry is None:
            raise ContractError(f"declarations.toml: no {where} for {relative}")
        logins = _read_list(entry, "logins", where)
        _check_logins(logins, where)
        tables_named = _read_list(entry, "tables", where)
        for table in tables_named:
            if table not in table_names:
                raise ContractError(f"declarations.toml: {where}: {table} is no table")
            if next(t for t in tables if t.name == table).scope == "installation":
                raise ContractError(f"declarations.toml: {where}: {table} is an installation table")
        found = PARAMETERS.search(text)
        if found is None:
            raise ContractError(f"{relative}: its second line must be -- parameters: ...")
        parameters: list[tuple[str, str]] = []
        if found.group(1).strip() != "none":
            for part in found.group(1).split(","):
                words = part.split()
                if len(words) < 2:
                    raise ContractError(
                        f"{relative}: a parameter is a name and a type: {part.strip()}"
                    )
                parameters.append((words[0], " ".join(words[1:])))
        reads_found.append(Read(path.stem, relative, text, tuple(parameters), logins, tables_named))
    missing = sorted(set(declared_reads) - {r.name for r in reads_found})
    if missing:
        raise ContractError(
            f"declarations.toml: [read.{missing[0]}] has no file reads/{missing[0]}.sql"
        )

    if not any(f.name == "contract_version" for f in functions):
        raise ContractError("functions/contract_version.sql is missing")
    return Sources(
        root=root,
        tables=order_tables(tables),
        functions=tuple(functions),
        reads=tuple(reads_found),
        files=tuple(sorted(files)),
    )


def read_source_version(root: Path) -> str:
    """The version in the source of contract_version(): its version line."""
    text = _read_text(root / "functions" / "contract_version.sql")
    found = VERSION_LINE.findall(text)
    if len(found) != 1:
        raise ContractError("functions/contract_version.sql: no single line RETURN '<version>';")
    return str(found[0][1])


def write_source_version(root: Path, version: str) -> str:
    """Write the version line; return the file's text before, so that a failed cut restores it."""
    path = root / "functions" / "contract_version.sql"
    before = path.read_bytes().decode("utf-8")
    read_source_version(root)
    after = VERSION_LINE.sub(
        lambda m: f"{m.group(1)}{version}{m.group(3)}", before.replace("\r\n", "\n")
    )
    path.write_bytes(after.encode("utf-8"))
    return before


def read_schema_shape(schema_sql: str) -> tuple[dict[str, set[str]], set[str]]:
    """The tables with their columns, and the functions, that a schema.sql creates (rule 5)."""
    tables = {name: set(read_columns(body)) for name, body in CREATE_TABLE.findall(schema_sql)}
    functions = set(CREATE_FUNCTION.findall(schema_sql))
    return tables, functions
