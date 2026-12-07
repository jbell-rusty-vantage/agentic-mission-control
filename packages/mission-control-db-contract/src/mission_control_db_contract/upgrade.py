"""Explicit, transactional cut upgrade to 1.1.5, preserving mission and catalog rows."""

from pathlib import Path

import psycopg
from psycopg import sql

from mission_control_db_contract.assemble import split_statements
from mission_control_db_contract.errors import ContractError
from mission_control_db_contract.install import (
    find_versions_folder,
    installer_lock,
    read_held_version,
)

TARGET = "1.1.5"
EARLIER = {"1.0.0", "1.1.0", "1.1.1", "1.1.2", "1.1.3", "1.1.4"}


def _statements(folder: Path, version: str) -> list[tuple[str, str]]:
    return split_statements((folder / version / "schema.sql").read_text(encoding="utf-8"))


def upgrade(connection: psycopg.Connection) -> str:
    """Use the reviewed cut's DDL for new objects, retaining rows and existing ownership."""
    with installer_lock(connection), connection.transaction():
        held = read_held_version(connection)
        if held == TARGET:
            return "unchanged"
        if held not in EARLIER or held is None:
            raise ContractError(f"no upgrade to {TARGET} from {held}")
        versions = find_versions_folder()
        previous = set(_statements(versions, held))
        connection.execute("SET LOCAL ROLE mc_owner")
        connection.execute("GRANT CREATE ON SCHEMA mission_control TO mc_installation")
        if held in {"1.0.0", "1.1.0", "1.1.1"}:
            connection.execute("""ALTER TABLE mission_control.principal
                ADD COLUMN catalog_items text[], ADD COLUMN operations text[],
                ADD CHECK ((catalog_items IS NULL) = (operations IS NULL)),
                ADD CHECK (operations IS NULL OR kind IN ('agent','person'))""")
        if held == "1.1.4":
            # Rebuild version-one derived entries lazily, leaving source pins and rows intact.
            connection.execute("TRUNCATE mission_control.catalog_projection")
        if held == "1.0.0":
            connection.execute("""ALTER TABLE mission_control.audit_row
                DROP CONSTRAINT audit_row_outcome_check,
                ADD CHECK (outcome IN ('sealed','approved','declined','revoked','started',
                  'principal_revoked','item_put','item_retired','item_revoked','definitions_approved'))""")
        old_find = held in {"1.0.0", "1.1.0", "1.1.1"}
        if old_find:
            connection.execute("SET LOCAL ROLE mc_installation")
            connection.execute("DROP FUNCTION mission_control.find_principal(text,text)")
        for role, statement in _statements(versions, TARGET):
            # Reapply the ACL after CREATE and repair installs upgraded by the first release.
            recreate = statement.startswith(
                (
                    "REVOKE EXECUTE ON FUNCTION mission_control.find_principal ",
                    "GRANT EXECUTE ON FUNCTION mission_control.find_principal ",
                )
            )
            if (role, statement) in previous and not recreate:
                continue
            if statement.startswith(
                (
                    "CREATE TABLE mission_control.audit_row (",
                    "CREATE TABLE mission_control.principal (",
                )
            ):
                continue
            connection.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(role)))
            if statement.startswith("CREATE FUNCTION"):
                statement = statement.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1)
            connection.execute(statement)
        connection.execute("SET LOCAL ROLE mc_owner")
        connection.execute("REVOKE CREATE ON SCHEMA mission_control FROM mc_installation")
        connection.execute("RESET ROLE")
        if read_held_version(connection) != TARGET:
            raise ContractError("upgrade did not establish the requested version")
    return "upgraded"
