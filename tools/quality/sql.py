"""The SQL enforcer: no statement written as a string, and the tenant setting in one file (02, 5.6,
7.3; R-02-31).

    ./dev check sql [--root <path>]

- `string`: a string literal of a Python file (a plain string, a part of an f-string, a part of a
  concatenation; not a docstring) whose text, with leading white space removed and in upper case,
  begins with one of the statement words below, followed by white space or the end of the
  string, and has that statement's structure, `STRUCTURE` (7.3's table; John's ruling on 02's
  build question 29). Every Python file off the waiting list is read, but the places of
  `tools/quality/sql-allowed.toml`. ruff's rule against SQL built from strings (S608) runs beside
  it, in `lint`.
- `setting`: the text `mc.tenant_id` in a file under `src/` other than
  `src/mission_control/adapters/postgres/scope.py` (01, 7.7).
"""

from __future__ import annotations

import re
import sys
from collections.abc import Iterator

from _enforcer import Context, EnforcerError, Violation, run_enforcer
from _tree import SOURCE, Tree, read_strings

ENFORCER = "sql"
RULES = ("string", "setting")
DATA = "tools/quality/sql-allowed.toml"
KEYS = ("path", "reason", "specification")
STATEMENT_WORDS = (
    "SELECT", "INSERT", "UPDATE", "DELETE", "WITH", "CREATE", "ALTER", "DROP", "GRANT", "REVOKE",
    "TRUNCATE", "BEGIN", "COMMIT", "ROLLBACK", "SET", "CALL", "COPY", "LOCK",
)  # fmt: skip
STATEMENT = re.compile(rf"^({'|'.join(STATEMENT_WORDS)})(\s|$)")
# 7.3's table: what must follow each word for the string to be a statement. A name may be quoted
# or qualified; the text is upper case, and may run over several lines.
NAME = r'(?:"[^"]+"|[A-Z_][A-Z0-9_$]*)(?:\.(?:"[^"]+"|[A-Z_][A-Z0-9_$]*))*'
OBJECT_KIND = (
    r"(?:TABLE|VIEW|INDEX|UNIQUE|ROLE|USER|SCHEMA|DATABASE|FUNCTION|PROCEDURE|TRIGGER|EXTENSION|"
    r"TYPE|SEQUENCE|POLICY|DOMAIN|MATERIALIZED|TEMP|TEMPORARY|OR\s+REPLACE|DEFAULT|SYSTEM)\b"
)
SELECT_ITEM = rf"(?:\*|[0-9]|'|{NAME}\s*\(|(?:CURRENT_USER|SESSION_USER|CURRENT_ROLE)\b)"
STRUCTURE = {
    "SELECT": rf"SELECT\s(?:.*\bFROM\b|\s*{SELECT_ITEM})",
    "INSERT": r"INSERT\s+INTO\b",
    "UPDATE": rf"UPDATE\s+(?:ONLY\s+)?{NAME}\s+SET\b",
    "DELETE": r"DELETE\s+FROM\b",
    "CREATE": rf"CREATE\s+{OBJECT_KIND}",
    "ALTER": rf"ALTER\s+{OBJECT_KIND}",
    "DROP": rf"DROP\s+{OBJECT_KIND}",
    "GRANT": r"GRANT\s.*\b(?:ON|TO)\b",
    "REVOKE": r"REVOKE\s.*\b(?:ON|FROM)\b",
    "TRUNCATE": rf"TRUNCATE\s+(?:TABLE\b|{NAME}\s*(?:;|$))",
    "CALL": rf"CALL\s+{NAME}\s*\(",
    "SET": rf"SET\s+(?:ROLE\b|(?:(?:LOCAL|SESSION)\s+)?{NAME}\s*(?:=|\bTO\b))",
    "COPY": (
        rf"COPY\s+(?:\(.*\)|{NAME}(?:\s*\([^)]*\))?)\s+(?:FROM|TO)\s+"
        r"(?:'|STDIN\b|STDOUT\b|PROGRAM\b)"
    ),
    "LOCK": rf"LOCK\s+(?:TABLE\b|{NAME}\s+IN\b.*\bMODE\b)",
    "WITH": rf"WITH\s+(?:RECURSIVE\s+)?{NAME}\s*(?:\([^)]*\)\s*)?AS\s*\(",
    "BEGIN": r"BEGIN\s+(?:TRANSACTION|WORK|ISOLATION)\b",
    "COMMIT": r"COMMIT\s+(?:TRANSACTION|WORK|AND|PREPARED)\b",
    "ROLLBACK": r"ROLLBACK\s+(?:TRANSACTION|WORK|TO|PREPARED)\b",
}
STRUCTURED = {word: re.compile(shape, re.DOTALL) for word, shape in STRUCTURE.items()}
SETTING = "mc.tenant_id"
SCOPE = f"{SOURCE}/adapters/postgres/scope.py"


def read_allowed(tree: Tree) -> tuple[str, ...]:
    data = tree.read_toml(DATA)
    rows = data.get("allowed", [])
    if not isinstance(rows, list):
        raise EnforcerError(f"{DATA}: [[allowed]] is not an array of tables")
    paths = []
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("path"), str):
            raise EnforcerError(f'{DATA}: a row has no key "path"')
        for key in KEYS:
            if not isinstance(row.get(key), str) or not row[key]:
                raise EnforcerError(f'{DATA}: the row of {row["path"]} has no key "{key}"')
        paths.append(row["path"])
    return tuple(paths)


def is_allowed(path: str, allowed: tuple[str, ...]) -> bool:
    return any(
        path == place or (place.endswith("/") and path.startswith(place)) for place in allowed
    )


def statement_word(text: str) -> str | None:
    """The statement word a string begins with when it is a SQL statement by 7.3 (the word, then
    the structure of its row), or None."""
    upper = text.lstrip().upper()
    match = STATEMENT.match(upper)
    if match is None or not STRUCTURED[match.group(1)].match(upper):
        return None
    return match.group(1)


def find_strings(
    tree: Tree, allowed: tuple[str, ...], paths: list[str] | None = None
) -> Iterator[Violation]:
    """Over every Python file of the tree, or over `paths` (the sweep's changed files, A8)."""
    for path in tree.files(suffix=".py") if paths is None else paths:
        if not path.endswith(".py") or is_allowed(path, allowed):
            continue
        found: dict[int, str] = {}
        for text, line in read_strings(tree.parse(path)):
            word = statement_word(text)
            if word and line not in found:
                found[line] = word
        for line, word in sorted(found.items()):
            yield Violation("string", path, f"a SQL statement written as a string ({word})", line)


def find_settings(tree: Tree, paths: list[str] | None = None) -> Iterator[Violation]:
    """Over every file under `src`, or over those of `paths` (the sweep's changed files, A8)."""
    for path in tree.files("src") if paths is None else paths:
        if path == SCOPE or not path.startswith("src/"):
            continue
        try:
            text = tree.read_text(path)
        except EnforcerError:
            continue  # a file that is not text holds no setting
        for number, line in enumerate(text.splitlines(), start=1):
            if SETTING in line:
                what = f"{SETTING} outside adapters/postgres/scope.py"
                yield Violation("setting", path, what, number)


def find_violations(context: Context) -> Iterator[Violation]:
    tree = Tree(context)
    yield from find_strings(tree, read_allowed(tree))
    yield from find_settings(tree)


if __name__ == "__main__":
    sys.exit(run_enforcer(ENFORCER, RULES, find_violations))
