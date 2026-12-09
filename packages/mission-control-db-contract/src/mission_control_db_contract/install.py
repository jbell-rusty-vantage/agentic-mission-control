"""`install(connection, logins, version)` and `installer_lock(connection)` (specification 02, 8,
the install), and the schema versions the package holds.

`connection` is the admin connection: locally the role `mc_admin`, which may create roles and owns
the database; the contract tool's own installs use the stock superuser on a disposable database.
`logins` maps login names to passwords and may be empty: a password is set only for a login it
holds, as a literal composed on the client for that one statement, never written to a file.

1. Read the version the database holds: none without the schema `mission_control`, otherwise
   `contract_version()`, called after `SET ROLE mc_installation`.
2. None: `roles.sql`; grant the two owning roles to the admin role with SET and without INHERIT,
   unless it is a superuser, which may `SET ROLE` to any role and so is granted nothing that
   would outlive a disposable database; the passwords asked for; the schema owned by `mc_owner`;
   `USAGE` and `CREATE` to `mc_installation` and `USAGE` to each login; `schema.sql`, each
   statement under the role its header names; `CREATE` revoked from `mc_installation`. One
   transaction.
3. The same version: the passwords asked for, and nothing else.
4. Another version: refused, with both named (`SchemaVersionError`).

`version` is the highest folder of `versions/` inside the range the release serves (8). That range
is 01's installer's, `bootstrap/install.py` (MCB-3), which reads it from `release.py`;
`list_versions` gives it the versions present, in the order of their numbers. Until the installer
exists, `./dev up` installs `find_newest_version()`.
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
from mission_control_db_contract.errors import ContractError, SchemaVersionError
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


def find_package_root() -> Path | None:
    """The package's root, `packages/mission-control-db-contract/`, when the tool runs from a clone
    (an editable install); None when it runs from a wheel, which holds no sources."""
    root = Path(__file__).resolve().parents[2]
    return root if (root / "declarations.toml").is_file() else None


def find_versions_folder() -> Path:
    """`versions/`, the package data `install` reads: in the wheel, or in the package's root."""
    shipped = resources.files("mission_control_db_contract") / "versions"
    if isinstance(shipped, Path) and shipped.is_dir():
        return shipped
    root = find_package_root()
    if root is None:
        raise ContractError("the package holds no versions/: neither a wheel's nor a clone's")
    return root / "versions"


def parse_version(text: str) -> tuple[int, int, int]:
    parts = text.split(".")
    if len(parts) != 3 or not all(p.isdigit() for p in parts):
        raise ContractError(f"{text} is not a version <major>.<minor>.<patch>")
    return int(parts[0]), int(parts[1]), int(parts[2])


def list_versions(folder: Path | None = None) -> list[str]:
    """The versions of a `versions/` folder that hold a `schema.sql`, in the order of their numbers
    (`1.9.0` before `1.10.0`). The package's own folder when none is given."""
    folder = find_versions_folder() if folder is None else folder
    if not folder.is_dir():
        return []
    found = [p.name for p in folder.iterdir() if p.is_dir() and (p / "schema.sql").is_file()]
    return sorted(found, key=parse_version)


def find_newest_version(folder: Path | None = None) -> str | None:
    """The highest version of a `versions/` folder, or None when it holds none."""
    found = list_versions(folder)
    return found[-1] if found else None


def find_version_before(version: str, folder: Path | None = None) -> str | None:
    """The highest version of a `versions/` folder below `version` with the same first number
    (8, rule 5), or None. The package's own folder when none is given."""
    wanted = parse_version(version)
    earlier = [
        v
        for v in list_versions(folder)
        if parse_version(v) < wanted and parse_version(v)[0] == wanted[0]
    ]
    return earlier[-1] if earlier else None


def read_held_version(connection: psycopg.Connection) -> str | None:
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
    folder = find_versions_folder() / version
    if not (folder / "schema.sql").is_file():
        raise ContractError(f"there is no schema version {version} in {folder.parent}")
    return install_from(connection, logins, folder, version)


def install_from(
    connection: psycopg.Connection, logins: Mapping[str, str], folder: Path, version: str
) -> Outcome:
    """Install the `roles.sql` and `schema.sql` of a folder, a version's or a `generated/` one, as
    the version `version`."""
    for login in logins:
        if login not in LOGINS:
            raise ContractError(f"{login} is not one of the eight logins")
    with connection.transaction():
        held = read_held_version(connection)
        if held is not None and held != version:
            raise SchemaVersionError(held, version)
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
    statements = split_statements(schema_sql)
    connection.execute(roles_sql)
    admin = connection.execute(
        "SELECT rolname, rolsuper FROM pg_roles WHERE rolname = current_user"
    ).fetchone()
    if admin is None:
        raise ContractError("current_user is no role of pg_roles")
    # Memberships are the cluster's: a superuser needs none, and they would outlive a disposable
    # database.
    for role in () if admin[1] else OWNING_ROLES:
        try:
            connection.execute(
                sql.SQL("GRANT {} TO {} WITH INHERIT FALSE, SET TRUE").format(
                    sql.Identifier(role), sql.Identifier(str(admin[0]))
                )
            )
        except psycopg.errors.InsufficientPrivilege as error:
            raise ContractError(
                f"the role {role} exists and {admin[0]} holds no ADMIN option on it: another role"
                " made it on this cluster before this install (locally: ./dev up --fresh, which"
                " installs before any disposable database is made)"
            ) from error
    connection.execute("CREATE SCHEMA mission_control AUTHORIZATION mc_owner")
    connection.execute("SET ROLE mc_owner")
    connection.execute("GRANT USAGE, CREATE ON SCHEMA mission_control TO mc_installation")
    # An earlier version's roles.sql makes fewer logins (1.6.55 adds mc_exit): each it makes.
    for login in (login for login in LOGINS if f"rolname = '{login}'" in roles_sql):
        connection.execute(
            sql.SQL("GRANT USAGE ON SCHEMA mission_control TO {}").format(sql.Identifier(login))
        )
    for role, statement in statements:
        connection.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(role)))
        try:
            connection.execute(statement)
        except psycopg.Error as error:
            first = statement.splitlines()[0]
            raise ContractError(f"schema.sql: as {role}: {first}: {error}".strip()) from error
    connection.execute("SET ROLE mc_owner")
    connection.execute("REVOKE CREATE ON SCHEMA mission_control FROM mc_installation")
    connection.execute("RESET ROLE")
