"""`install(connection, logins, version)` and `installer_lock(connection)` (specification 02, 8,
the install).

`connection` is the admin connection: locally the role `mc_admin`, which may create roles and owns
the database; the contract tool's own installs use the stock superuser on a disposable database.
`logins` maps login names to passwords and may be empty: a password is set only for a login it
holds, as a literal composed on the client for that one statement, never written to a file.

1. Read the version the database holds: none without the schema `mission_control`, otherwise
   `contract_version()`, called after `SET ROLE mc_installation`.
2. None: `roles.sql`; grant the two owning roles to the admin role with SET and without INHERIT;
   the passwords asked for; the schema owned by `mc_owner`; `USAGE` and `CREATE` to
   `mc_installation` and `USAGE` to each login; `schema.sql`, each statement under the role its
   header names; `CREATE` revoked from `mc_installation`. One transaction.
3. The same version: the passwords asked for, and nothing else.
4. Another version: refused, with both named.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from importlib import resources
from pathlib import Path
from typing import Literal

import psycopg
from psycopg import sql

from mission_control_db_contract.assemble import split_statements
from mission_control_db_contract.errors import ContractError, InstallRefused
from mission_control_db_contract.sources import LOGINS, OWNING_ROLES

# The installer's advisory lock: one fixed key, held for the installer's whole run (01, 7.9 step 2).
INSTALLER_LOCK_KEY = 0x6D635F696E7374  # "mc_inst"

Outcome = Literal["installed", "unchanged"]


@contextmanager
def installer_lock(connection: psycopg.Connection) -> Iterator[None]:
    """Hold PostgreSQL's session advisory lock under the installer's key until the block ends."""
    connection.execute("SELECT pg_advisory_lock(%s)", (INSTALLER_LOCK_KEY,))
    if not connection.autocommit:
        connection.commit()
    try:
        yield
    finally:
        connection.execute("SELECT pg_advisory_unlock(%s)", (INSTALLER_LOCK_KEY,))
        if not connection.autocommit:
            connection.commit()


def versions_folder() -> Path:
    """`versions/`, the package data `install` reads: in the wheel, or beside `src/` in a clone."""
    shipped = resources.files("mission_control_db_contract") / "versions"
    if isinstance(shipped, Path) and shipped.is_dir():
        return shipped
    return Path(__file__).resolve().parents[2] / "versions"


def held_version(connection: psycopg.Connection) -> str | None:
    """The schema version the database holds, or None when the schema does not exist."""
    exists = connection.execute(
        "SELECT 1 FROM pg_namespace WHERE nspname = 'mission_control'"
    ).fetchone()
    if exists is None:
        return None
    connection.execute("SET ROLE mc_installation")
    try:
        row = connection.execute("SELECT mission_control.contract_version()").fetchone()
    finally:
        connection.execute("RESET ROLE")
    if row is None:
        raise ContractError("contract_version() returned no row")
    return str(row[0])


def install(connection: psycopg.Connection, logins: Mapping[str, str], version: str) -> Outcome:
    """Install `versions/<version>/` on the database of `connection` (02, 8, the install)."""
    folder = versions_folder() / version
    if not (folder / "schema.sql").is_file():
        raise ContractError(f"there is no schema version {version} in {versions_folder()}")
    return install_from(connection, logins, folder, version)


def _read_manifest_version(folder: Path) -> str:
    import json

    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    version = manifest.get("version")
    if not isinstance(version, str):
        raise ContractError(f"{folder}/manifest.json names no version")
    return version


def install_from(
    connection: psycopg.Connection,
    logins: Mapping[str, str],
    folder: Path,
    version: str | None = None,
) -> Outcome:
    """Install the `roles.sql` and `schema.sql` of a folder: a version's, or a `generated/` one."""
    for login in logins:
        if login not in LOGINS:
            raise ContractError(f"{login} is not one of the seven logins")
    asked = version or _read_manifest_version(folder)
    with connection.transaction():
        held = held_version(connection)
        if held is not None and held != asked:
            raise InstallRefused(held, asked)
        if held is None:
            _install_new(connection, folder)
        for login, password in sorted(logins.items()):
            connection.execute(
                sql.SQL("ALTER ROLE {} PASSWORD {}").format(
                    sql.Identifier(login), sql.Literal(password)
                )
            )
    return "installed" if held is None else "unchanged"


def _install_new(connection: psycopg.Connection, folder: Path) -> None:
    roles_sql = (folder / "roles.sql").read_text(encoding="utf-8")
    schema_sql = (folder / "schema.sql").read_text(encoding="utf-8")
    connection.execute(roles_sql)
    admin = connection.execute("SELECT current_user").fetchone()
    assert admin is not None
    for role in OWNING_ROLES:
        try:
            connection.execute(
                sql.SQL("GRANT {} TO {} WITH INHERIT FALSE, SET TRUE").format(
                    sql.Identifier(role), sql.Identifier(str(admin[0]))
                )
            )
        except psycopg.errors.InsufficientPrivilege as error:
            raise ContractError(
                f"the role {role} exists and {admin[0]} holds no ADMIN option on it:"
                " another role made it"
                " on this cluster before this install (locally: ./dev up --fresh,"
                " which installs before"
                " any disposable database is made)"
            ) from error
    connection.execute("CREATE SCHEMA mission_control AUTHORIZATION mc_owner")
    connection.execute("SET ROLE mc_owner")
    connection.execute("GRANT USAGE, CREATE ON SCHEMA mission_control TO mc_installation")
    for login in LOGINS:
        connection.execute(
            sql.SQL("GRANT USAGE ON SCHEMA mission_control TO {}").format(sql.Identifier(login))
        )
    for role, statement in split_statements(schema_sql):
        connection.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(role)))
        try:
            connection.execute(statement)
        except psycopg.Error as error:
            first = statement.splitlines()[0]
            raise ContractError(f"schema.sql: as {role}: {first}: {error}".strip()) from error
    connection.execute("SET ROLE mc_owner")
    connection.execute("REVOKE CREATE ON SCHEMA mission_control FROM mc_installation")
    connection.execute("RESET ROLE")
