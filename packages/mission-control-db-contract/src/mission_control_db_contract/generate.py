"""`mc-db-contract generate`: the sources into `generated/` (specification 02, 8, the tool;
5.14).

It reads the sources, installs them on a disposable database with `install`, prepares each read
there to learn its columns, their types and whether each can be null, and writes `roles.sql`,
`schema.sql`, `wrappers/` (with `row_types.py`) and `manifest.json`. Two runs on unchanged
sources give the same bytes: nothing it writes depends on the time or the database's name.
`version`, `cut_at` and `specifications` are given by `cut`; a plain `generate` keeps those of the
manifest it replaces. Each wrapper file imports only the names it uses.
"""

from __future__ import annotations

import builtins
import hashlib
import json
import keyword
import re
import shutil
import subprocess
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

import psycopg

from mission_control_db_contract.assemble import assemble_roles, assemble_schema
from mission_control_db_contract.disposable import disposable_database
from mission_control_db_contract.errors import ContractError
from mission_control_db_contract.install import install_from
from mission_control_db_contract.sources import (
    Function,
    Read,
    Sources,
    read_source_version,
    read_sources,
)

WRAPPERS_IN_SRC = Path("src") / "mission_control" / "adapters" / "postgres" / "wrappers"

# PostgreSQL's type names, as format_type prints them, to the Python types of a row or an argument.
PYTHON_TYPES = {
    "uuid": "UUID", "text": "str", "character varying": "str", "boolean": "bool",
    "integer": "int", "bigint": "int", "smallint": "int", "numeric": "Decimal",
    "double precision": "float", "real": "float", "jsonb": "JsonValue", "json": "JsonValue",
    "timestamp with time zone": "datetime", "date": "date", "bytea": "bytes",
    "text[]": "list[str]", "uuid[]": "list[UUID]", "integer[]": "list[int]",
    "bigint[]": "list[int]", "jsonb[]": "list[JsonValue]", "interval": "timedelta",
    "inet": "str",  # 10: a sandbox's exit address, given as its text form
}  # fmt: skip
SCOPE_MODULE = "mission_control.adapters.postgres.scope"


@dataclass(frozen=True)
class Column:
    name: str
    sql_type: str
    nullable: bool


@dataclass(frozen=True)
class ReadShape:
    """A read, the types of its parameters and its columns, as PostgreSQL describes it."""

    read: Read
    parameter_types: tuple[str, ...]
    columns: tuple[Column, ...]


def hash_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def find_python_type(sql_type: str, where: str) -> str:
    found = PYTHON_TYPES.get(sql_type)
    if found is None:
        raise ContractError(f"{where}: the type {sql_type} has no Python type in the wrappers")
    return found


def read_manifest(folder: Path) -> dict[str, object]:
    """The `manifest.json` of a `generated/` or a `versions/<version>/` folder; {} without one."""
    path = folder / "manifest.json"
    if not path.is_file():
        return {}
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise ContractError(f"{path} does not parse: {error}") from error
    if not isinstance(loaded, dict):
        raise ContractError(f"{path} is not a JSON object")
    return loaded


def describe_read(connection: psycopg.Connection, read: Read) -> ReadShape:
    """Prepare a read and learn its parameters' and columns' types, and which columns can be
    null."""
    text = read.text.strip().rstrip(";")
    name = f"mc_describe_{read.name}"
    pgconn = connection.pgconn
    prepared = pgconn.prepare(name.encode(), text.encode())
    if prepared.error_message:
        raise ContractError(
            f"{read.path}: does not prepare: {prepared.error_message.decode().strip()}"
        )
    described = pgconn.describe_prepared(name.encode())
    parameter_oids = [described.param_type(i) for i in range(described.nparams)]
    if len(parameter_oids) != len(read.parameters):
        raise ContractError(
            f"{read.path}: -- parameters: names {len(read.parameters)}, "
            f"the SELECT takes {len(parameter_oids)}"
        )
    parameter_types = tuple(_format_type(connection, oid) for oid in parameter_oids)
    columns = []
    for index in range(described.nfields):
        field = (described.fname(index) or b"").decode()
        sql_type = _format_type(connection, described.ftype(index))
        nullable = True
        table, number = described.ftable(index), described.ftablecol(index)
        if table and number:
            row = connection.execute(
                "SELECT attnotnull FROM pg_attribute WHERE attrelid = %s AND attnum = %s",
                (table, number),
            ).fetchone()
            nullable = not (row and row[0])
        columns.append(Column(field, sql_type, nullable))
    connection.execute(f"DEALLOCATE {name}")
    return ReadShape(read, parameter_types, tuple(columns))


def _format_type(connection: psycopg.Connection, oid: int) -> str:
    row = connection.execute("SELECT format_type(%s, NULL)", (oid,)).fetchone()
    if row is None:
        raise ContractError(f"format_type({oid}) returned no row")
    return str(row[0])


def _name_class(read: Read) -> str:
    return "".join(word.capitalize() for word in read.name.split("_")) + "Row"


def _format_tuple(names: Iterable[str]) -> str:
    listed = list(names)
    if len(listed) == 1:
        return f"({listed[0]},)"
    return "(" + ", ".join(listed) + ")"


def _format_argument(name: str) -> str:
    """A parameter's name as a Python argument: `_` after a keyword or a builtin's name."""
    return f"{name}_" if keyword.iskeyword(name) or hasattr(builtins, name) else name


def _list_type_imports(annotations: Iterable[str], *, any_used: bool = False) -> list[str]:
    """The standard-library imports, and `JsonValue`, that a file's annotations use."""
    names = {word for annotation in annotations for word in re.findall(r"\w+", annotation)}
    lines = []
    times = [n for n in ("date", "datetime", "timedelta") if n in names]
    if times:
        lines.append(f"from datetime import {', '.join(times)}")
    if "Decimal" in names:
        lines.append("from decimal import Decimal")
    if any_used or "JsonValue" in names:
        lines.append("from typing import Any")
    if "UUID" in names:
        lines.append("from uuid import UUID")
    return lines


def _render_json_alias(annotations: Iterable[str]) -> list[str]:
    used = any("JsonValue" in annotation for annotation in annotations)
    return ["", "JsonValue = Any"] if used else []


def render_row_types(shapes: list[ReadShape]) -> str:
    annotations: list[str] = []
    classes: list[str] = []
    for each in shapes:
        classes += ["", "", "@dataclass(frozen=True)", f"class {_name_class(each.read)}:"]
        classes.append(f'    """A row of reads/{each.read.name}.sql."""')
        classes.append("")
        for column in each.columns:
            annotation = find_python_type(column.sql_type, each.read.path)
            annotations.append(annotation)
            if column.nullable:
                annotation += " | None"
            classes.append(f"    {column.name}: {annotation}")
    imports = (["from dataclasses import dataclass"] if shapes else []) + _list_type_imports(
        annotations
    )
    lines = [
        '"""The row type of each named read. '
        'Generated by mc-db-contract from the reads; never edited."""',
        "",
        "from __future__ import annotations",
        "",
        *imports,
        *_render_json_alias(annotations),
        "",
        "__all__ = [" + ", ".join(f'"{_name_class(d.read)}"' for d in shapes) + "]",
        *classes,
    ]
    return "\n".join(lines) + "\n"


def render_reads(shapes: list[ReadShape]) -> str:
    annotations: list[str] = []
    body: list[str] = []
    for each in shapes:
        constant = each.read.name.upper()
        text = each.read.text.strip().rstrip(";")
        sql_lines = text.splitlines()
        body += ["", f"{constant} = ("]
        body += [f"    {json.dumps(line + chr(10))}" for line in sql_lines[:-1]]
        body += [f"    {json.dumps(sql_lines[-1])}", ")", "", ""]
        types = [find_python_type(t, each.read.path) for t in each.parameter_types]
        annotations += types
        arguments = ", ".join(
            f"{_format_argument(name)}: {python} | None"
            for (name, _), python in zip(each.read.parameters, types, strict=True)
        )
        values = _format_tuple(_format_argument(name) for name, _ in each.read.parameters)
        cls = f"row_types.{_name_class(each.read)}"
        body.append(
            f"async def {each.read.name}(pool: LoginPool, scope: Scope"
            + (f", {arguments}" if arguments else "")
            + f") -> list[{cls}]:"
        )
        body.append(f'    """reads/{each.read.name}.sql."""')
        body.append(f"    rows = await run_read(pool, scope, {constant}, {values})")
        body.append(f"    return [{cls}(**row) for row in rows]")
    standard = _list_type_imports(annotations)
    lines = [
        '"""A wrapper for each named read: `run_read` with the read\'s text. '
        'Generated; never edited."""',
        "",
        "from __future__ import annotations",
        "",
        *standard,
        *([""] if standard else []),
        *(
            [
                f"from {SCOPE_MODULE} import LoginPool, Scope, run_read",
                "from mission_control.adapters.postgres.wrappers import row_types",
            ]
            if shapes
            else []
        ),
        *_render_json_alias(annotations),
        *body,
    ]
    return "\n".join(lines) + "\n"


def render_functions(sources: Sources, connection: psycopg.Connection) -> str:
    annotations: list[str] = []
    body: list[str] = []
    scope_names = {"LoginPool"}
    for function in sorted((f for f in sources.functions if not f.internal), key=lambda f: f.name):
        arguments = [
            (name, find_python_type(sql_type, function.path))
            for name, sql_type in _read_arguments(connection, function)
        ]
        annotations += [python for _, python in arguments]
        signature = ", ".join(f"{_format_argument(n)}: {python} | None" for n, python in arguments)
        values = _format_tuple(_format_argument(n) for n, _ in arguments)
        body += ["", ""]
        if function.scope == "installation":
            scope_names.add("call_installation_function")
            head = f"async def {function.name}(pool: LoginPool" + (
                f", {signature}" if signature else ""
            )
            body.append(head + ") -> Any:")
            body.append(f'    """functions/{function.name}.sql, installation-scoped."""')
            body.append(
                f'    return await call_installation_function(pool, "{function.name}", {values})'
            )
        else:
            scope_names.update(("Scope", "call_function"))
            head = f"async def {function.name}(pool: LoginPool, scope: Scope" + (
                f", {signature}" if signature else ""
            )
            body.append(head + ") -> Any:")
            body.append(f'    """functions/{function.name}.sql."""')
            body.append(f'    return await call_function(pool, scope, "{function.name}", {values})')
    lines = [
        '"""A wrapper for each contract function: one scoped call. Generated; never edited."""',
        "",
        "from __future__ import annotations",
        "",
        *_list_type_imports(annotations, any_used=True),
        "",
        f"from {SCOPE_MODULE} import {', '.join(sorted(scope_names, key=_rank_import))}",
        *_render_json_alias(annotations),
        *body,
    ]
    return "\n".join(lines) + "\n"


def _rank_import(name: str) -> tuple[int, str]:
    """isort's order of the names of one import: constants, then classes, then functions."""
    kind = 0 if name.isupper() else 1 if name[:1].isupper() else 2
    return kind, name


def _read_arguments(connection: psycopg.Connection, function: Function) -> list[tuple[str, str]]:
    row = connection.execute(
        "SELECT p.proargnames, ARRAY(SELECT format_type(t, NULL) FROM unnest(p.proargtypes) t)"
        " FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace"
        " WHERE n.nspname = 'mission_control' AND p.proname = %s",
        (function.name,),
    ).fetchone()
    if row is None:
        raise ContractError(f"{function.path}: not created by the install")
    names, types = row[0] or [], row[1] or []
    return [
        (names[i] if i < len(names) and names[i] else f"arg{i + 1}", types[i])
        for i in range(len(types))
    ]


def generate(
    root: Path,
    target: Path,
    *,
    cut: dict[str, object] | None = None,
) -> Path:
    """Write `generated/` for the package at `root` into `target`; returns `target`.

    `cut` holds `version`, `cut_at` and `specifications` when `cut` runs it; otherwise they are the
    manifest's that `target` held, or null and empty before any cut. The disposable database is
    made on the stack of the tree that holds `root`, or on the cluster `DEV_POSTGRES_URL` names.
    """
    sources = read_sources(root)
    roles_sql, schema_sql = assemble_roles(), assemble_schema(sources)
    staging = target.parent / f".{target.name}.staging"
    if staging.exists():
        shutil.rmtree(staging)
    (staging / "wrappers").mkdir(parents=True)
    (staging / "roles.sql").write_bytes(roles_sql.encode("utf-8"))
    (staging / "schema.sql").write_bytes(schema_sql.encode("utf-8"))
    previous = read_manifest(target)
    header = cut or {
        "version": previous.get("version"),
        "cut_at": previous.get("cut_at"),
        "specifications": previous.get("specifications", []),
    }
    try:
        with disposable_database(root) as connection:
            install_from(connection, {}, staging, read_source_version(root))
            shapes = [describe_read(connection, read) for read in sources.reads]
            functions_py = render_functions(sources, connection)
        wrappers = {
            "__init__.py": (
                '"""The generated wrappers of the contract package (02, section 8). '
                'Never edited."""\n'
            ),
            "functions.py": functions_py,
            "reads.py": render_reads(shapes),
            "row_types.py": render_row_types(shapes),
        }
        for name, text in wrappers.items():
            (staging / "wrappers" / name).write_bytes(text.encode("utf-8"))
        format_wrappers(staging / "wrappers")
        generated_files = sorted(
            p.relative_to(staging).as_posix() for p in staging.rglob("*") if p.is_file()
        )
        manifest = {
            "version": header["version"],
            "cut_at": header["cut_at"],
            "specifications": header["specifications"],
            "sources": [
                {"path": path, "sha256": hash_bytes((root / path).read_bytes())}
                for path in sources.files
            ],
            "generated": [
                {"path": f"generated/{path}", "sha256": hash_bytes((staging / path).read_bytes())}
                for path in generated_files
            ],
        }
        (staging / "manifest.json").write_bytes(
            (json.dumps(manifest, indent=2) + "\n").encode("utf-8")
        )
        if target.exists():
            shutil.rmtree(target)
        staging.rename(target)
    finally:
        if staging.exists():
            shutil.rmtree(staging)
    return target


def format_wrappers(folder: Path) -> None:
    """Format the wrappers with the ruff that `uv.lock` pins, so that they are what the repository
    writes."""
    done = subprocess.run(
        [sys.executable, "-m", "ruff", "format", "--quiet", "--line-length", "100", str(folder)],
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    if done.returncode != 0:
        raise ContractError(
            f"ruff format of the wrappers failed: {done.stderr.strip() or done.stdout.strip()}"
        )


def copy_wrappers(generated: Path, repository: Path) -> None:
    """Copy `generated/wrappers/` over `src/mission_control/adapters/postgres/wrappers/`."""
    destination = repository / WRAPPERS_IN_SRC
    if destination.exists():
        shutil.rmtree(destination)
    shutil.copytree(generated / "wrappers", destination)
