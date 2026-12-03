"""Defect: `sql.string` names a string that is no statement (a sentence, one word, Git's `commit`,
the help text "copy .env.example to .env ..."), or lets a true statement pass because it has no
`FROM`, spans lines, or calls a function (02, 7.3, "What a SQL statement written as a string is";
John's ruling on 02's build question 29).

One case for each row of 7.3's table and for each kind of English the head holds; the statements are
those the head's allowed places send, and the planted violation's. The runner of planted violations
holds the enforcer whole; this holds the structure test alone, `sql.statement_word`.
"""

from __future__ import annotations

import ast
import importlib.util
import sys
from pathlib import Path

import pytest

ENFORCERS = Path(__file__).resolve().parents[2] / "tools" / "quality"
sys.path.append(str(ENFORCERS))  # after the standard library: see tools/quality/_launch.py
SPEC = importlib.util.spec_from_file_location("quality_sql", ENFORCERS / "sql.py")
assert SPEC is not None and SPEC.loader is not None
SQL = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(SQL)

STATEMENTS = {
    "select * from run where id = $1": "SELECT",
    "SELECT rolname, rolpassword FROM pg_authid WHERE rolname = ANY(%s) ORDER BY 1": "SELECT",
    "SELECT 1": "SELECT",
    "SELECT current_user": "SELECT",
    "SELECT mission_control.contract_version()": "SELECT",
    "SELECT set_config('statement_timeout', %s, false)": "SELECT",
    "SELECT 'x'": "SELECT",
    "\n    SELECT a,\n           b\n    FROM mission_control.run\n": "SELECT",
    "INSERT INTO run (id) VALUES ($1)": "INSERT",
    "UPDATE run SET status = $2 WHERE id = $1": "UPDATE",
    "DELETE FROM run WHERE id = $1": "DELETE",
    "CREATE ROLE {} CREATEROLE": "CREATE",
    "CREATE DATABASE mission_control OWNER mc_admin": "CREATE",
    "CREATE OR REPLACE FUNCTION f() RETURNS int": "CREATE",
    "ALTER TABLE run ADD COLUMN note text": "ALTER",
    "ALTER DEFAULT PRIVILEGES REVOKE ALL ON TABLES FROM PUBLIC": "ALTER",
    "DROP TABLE run": "DROP",
    "GRANT CREATE ON DATABASE {} TO {}": "GRANT",
    "GRANT mc_owner TO mc_admin": "GRANT",
    "REVOKE {} FROM {} GRANTED BY {}": "REVOKE",
    "TRUNCATE TABLE run": "TRUNCATE",
    "TRUNCATE run;": "TRUNCATE",
    "CALL mission_control.admit_units($1)": "CALL",
    "SET ROLE mc_installation": "SET",
    "SET LOCAL mc.tenant_id = $1": "SET",
    "SET default_transaction_read_only = on": "SET",
    "SET search_path TO mission_control": "SET",
    "COPY run TO STDOUT": "COPY",
    "COPY run (id, status) FROM STDIN": "COPY",
    "COPY (SELECT 1) TO '/tmp/out.csv'": "COPY",
    "LOCK TABLE run": "LOCK",
    "LOCK run IN ACCESS EXCLUSIVE MODE": "LOCK",
    "WITH recent AS (SELECT 1) SELECT * FROM recent": "WITH",
    "WITH RECURSIVE tree(id) AS (SELECT 1) SELECT * FROM tree": "WITH",
    "BEGIN WORK": "BEGIN",
    "BEGIN ISOLATION LEVEL SERIALIZABLE": "BEGIN",
    "COMMIT AND CHAIN": "COMMIT",
    "COMMIT TRANSACTION": "COMMIT",
    "ROLLBACK TO SAVEPOINT before_write": "ROLLBACK",
    'UPDATE "run" SET status = $2': "UPDATE",
    'LOCK "mission_control"."run" IN ACCESS SHARE MODE': "LOCK",
    "TRUNCATE run": "TRUNCATE",
    # The edge of the ruling: English that has a statement's structure is read as one. 7.3's table,
    # not the meaning, decides; such a sentence is written another way, or in an allowed place.
    "Select the runs from the ledger": "SELECT",
    "Set it to the default": "SET",
    "Grant access to the owner": "GRANT",
    "Revoke the key from the store": "REVOKE",
    "Delete from the queue what was sent": "DELETE",
}

NOT_STATEMENTS = (
    "Alter the plan before the run starts",  # ALTER: no object kind follows
    "alter",
    "Revoke it when the person leaves",  # REVOKE: no FROM follows
    "revoke",
    "copy .env.example to .env and fill in the values you need",  # tools/dev/dev_cli.py, its help
    "Call it with a credential of a kind the operation allows.",  # a remedy of edge_codes.py
    "Update the client to the server's release, then send the act again.",
    "Select the rows you want",
    "select",  # the canon's word, in the compiler
    "call",
    "Lock",
    "grant",
    "DELETE",  # an HTTP method, in the MCP binder
    "commit",  # Git's word
    "COMMIT",
    "COMMIT;",  # the word is not followed by white space: the first clause leaves it out
    "rollback",
    "begin the walk",
    " with no name: ",  # a part of an f-string
    "set up the stack first",
    "create a profile first",
    "drop the claim when the walk ends",
    "truncate the text to its first line",
    "insert a row by hand",
    "",
)


@pytest.mark.parametrize(("text", "word"), STATEMENTS.items(), ids=list(STATEMENTS))
def test_a_statement_is_named_with_its_word(text: str, word: str) -> None:
    assert SQL.statement_word(text) == word


@pytest.mark.parametrize("text", NOT_STATEMENTS)
def test_text_that_is_no_statement_passes(text: str) -> None:
    assert SQL.statement_word(text) is None


SOURCE = '''
"""SELECT * FROM run: a docstring documents, and is not read."""
NAME = "run"
PART = f"SELECT * FROM {NAME} WHERE id = $1"
JOINED = "SELECT id " "FROM run"
ADDED = "UPDATE run " + "SET status = $1"
'''


def test_the_strings_read_are_the_parts_of_f_strings_and_concatenations() -> None:
    """7.3: "a plain string, a part of an f-string, or a part of a concatenation", and not a
    docstring (02's build question 35): what `_tree.read_strings` gives `sql.string`."""
    strings = dict(SQL.read_strings(ast.parse(SOURCE)))
    named = {text: SQL.statement_word(text) for text in strings}
    assert named["SELECT * FROM "] == "SELECT"  # the f-string's first part
    assert named["SELECT id FROM run"] == "SELECT"  # Python joins adjacent literals into one
    # Each part of a `+` is judged alone: "UPDATE run " has no SET; "SET status = $1" is a SET.
    assert named["UPDATE run "] is None and named["SET status = $1"] == "SET"
    assert not any(text.startswith("SELECT * FROM run:") for text in strings)


def test_an_allowed_folder_covers_what_is_under_it() -> None:
    allowed = (
        "packages/mission-control-db-contract/",
        "src/mission_control/adapters/postgres/scope.py",
    )
    assert SQL.is_allowed("packages/mission-control-db-contract/src/x.py", allowed)
    assert SQL.is_allowed("src/mission_control/adapters/postgres/scope.py", allowed)
    assert not SQL.is_allowed("src/mission_control/adapters/postgres/scope_more.py", allowed)
    assert not SQL.is_allowed("packages/mission-control-db-contractor/x.py", allowed)
