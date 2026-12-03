"""SD-173 for pure rules and draft checking (01 §16.2 and 03 §8).

The application hands persistence to a port. Only the PostgreSQL adapter opens the
execution database. Contract writes target its mission_control schema. Object storage
owns immutable blob bytes, and never becomes a writable store for the pure rules.
"""

from __future__ import annotations

import ast
import re
import sys
from collections.abc import Iterator

from _enforcer import Context, Violation, run_enforcer
from _tree import SOURCE, Tree, read_imports, read_strings

ENFORCER = "execution_state"
RULES = ("database", "files", "schema")
POSTGRES = {"asyncpg", "psycopg", "psycopg2"}
OTHER_STORES = {"sqlite3", "shelve", "dbm", "redis", "pymongo", "motor", "sqlalchemy"}
CONTRACT = "packages/mission-control-db-contract"
IDENTIFIER = r'(?:"(?:[^"]|"")+"|[a-z_][a-z_0-9$]*)'
TARGET = rf"(?:{IDENTIFIER}\s*\.\s*)?{IDENTIFIER}"
WRITES = re.compile(
    rf"\b(?:insert\s+into|merge\s+into|delete\s+from|create\s+table(?:\s+if\s+not\s+exists)?)"
    rf"\s+(?:only\s+)?(?P<target>{TARGET})|\bupdate\s+(?:only\s+)?(?P<updated>{TARGET})\s+"
    rf"(?:(?:as\s+)?{IDENTIFIER}\s+)?set\b|"
    rf"\bcopy\s+(?P<copied>{TARGET})\s*(?:\([^)]*\)\s*)?from\b",
    re.IGNORECASE,
)
COMMENTS = re.compile(r"--[^\n]*|/\*.*?\*/", re.DOTALL)
PINNED_SCHEMA = re.compile(
    r"\bset\s+search_path\s*=\s*mission_control\s*,\s*pg_temp\b", re.IGNORECASE
)


def schema_writes(path: str, sql: str, first_line: int = 1) -> Iterator[Violation]:
    """Unqualified writes in contract functions use their declared search_path."""
    sql = COMMENTS.sub(lambda match: "\n" * match.group().count("\n") + " ", sql)
    pinned = path.startswith((f"{CONTRACT}/functions/", f"{CONTRACT}/internal/")) and bool(
        PINNED_SCHEMA.search(sql)
    )
    for match in WRITES.finditer(sql):
        target = match["target"] or match["updated"] or match["copied"]
        parts = re.split(r"\s*\.\s*", target, maxsplit=1)
        if len(parts) == 2:
            if parts[0] == '"mission_control"' or parts[0].lower() == "mission_control":
                continue
        elif pinned:
            continue
        yield Violation(
            "schema",
            path,
            f"write to {target} outside the mission_control schema",
            first_line + sql.count("\n", 0, match.start()),
        )


def file_writes(module: ast.Module) -> Iterator[int]:
    """Named filesystem destinations are durable. A context-managed temporary spool has none."""
    for node in ast.walk(module):
        if not isinstance(node, ast.Call):
            continue
        if isinstance(node.func, ast.Attribute) and node.func.attr in {"write_bytes", "write_text"}:
            yield node.lineno
            continue
        if isinstance(node.func, ast.Name) and node.func.id == "open":
            position = 1
        elif isinstance(node.func, ast.Attribute) and node.func.attr == "open":
            # Path.open(mode), or io.open(path, mode).
            position = int(isinstance(node.func.value, ast.Name) and node.func.value.id == "io")
        else:
            continue
        mode = next((kw.value for kw in node.keywords if kw.arg == "mode"), None)
        if mode is None and len(node.args) > position:
            mode = node.args[position]
        if isinstance(mode, ast.Constant) and isinstance(mode.value, str):
            flags = set(mode.value)
            if flags <= set("rwaxbt+") and flags & set("wax+"):
                yield node.lineno


def find_violations(context: Context) -> Iterator[Violation]:
    tree = Tree(context)
    for path in tree.files(SOURCE, ".py"):
        module = tree.parse(path)
        drivers = {
            (item.line, item.module.partition(".")[0]) for item in read_imports(module, path)
        }
        for line, name in sorted(drivers):
            if name in OTHER_STORES or (
                name in POSTGRES
                and not path.startswith(f"{SOURCE}/adapters/postgres/")
                and path != f"{SOURCE}/bootstrap/install.py"
            ):
                yield Violation("database", path, f"database driver {name} outside its store", line)
        if path.startswith((f"{SOURCE}/domain/", f"{SOURCE}/application/", f"{SOURCE}/adapters/")):
            for line in file_writes(module):
                yield Violation("files", path, "runtime writes to a durable file", line)
        for sql, line in read_strings(module):
            yield from schema_writes(path, sql, line)
    for folder in ("tables", "functions", "internal", "reads"):
        for path in tree.files(f"{CONTRACT}/{folder}", ".sql"):
            yield from schema_writes(path, tree.read_text(path))


if __name__ == "__main__":
    sys.exit(run_enforcer(ENFORCER, RULES, find_violations))
