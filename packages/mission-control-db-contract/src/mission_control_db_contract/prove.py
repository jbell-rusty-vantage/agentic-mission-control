"""`mc-db-contract prove` (specification 02, 8, the tool; 9.5).

`prove` installs a `generated/` folder on a disposable database and runs the contract check;
installs the same version again, which must change nothing that an install could change; and tries
the version before, which must be refused naming both, when one is before it. Each part it proved
is printed on stderr. `prove --generated` installs a folder and runs the check only (AC-5).
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import psycopg

from mission_control_db_contract.check import run_check
from mission_control_db_contract.disposable import disposable_database
from mission_control_db_contract.errors import SchemaVersionError
from mission_control_db_contract.install import install_from, list_versions, parse_version
from mission_control_db_contract.sources import (
    LOGINS,
    OWNING_ROLES,
    read_source_version,
    read_sources,
)

# What an install could change, read from PostgreSQL's catalogs: the schema's objects with their
# definitions, owners and grants; the columns; the constraints; row-level security; the policies
# with their command, permissiveness, roles and expressions; and the nine roles' attributes and
# memberships, which are the cluster's.
FINGERPRINT = """
SELECT 'schema', n.nspname, pg_get_userbyid(n.nspowner), coalesce(n.nspacl::text, ''), ''
  FROM pg_namespace n WHERE n.nspname = 'mission_control'
UNION ALL
SELECT 'class', c.relname, c.relkind::text || ' ' || pg_get_userbyid(c.relowner),
       coalesce(c.relacl::text, ''),
       c.relrowsecurity::text || ' ' || c.relforcerowsecurity::text
  FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
 WHERE n.nspname = 'mission_control'
UNION ALL
SELECT 'column', c.relname || '.' || a.attname, format_type(a.atttypid, a.atttypmod),
       a.attnotnull::text, coalesce(pg_get_expr(d.adbin, d.adrelid), '')
  FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid
  JOIN pg_namespace n ON n.oid = c.relnamespace
  LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
 WHERE n.nspname = 'mission_control' AND a.attnum > 0 AND NOT a.attisdropped
UNION ALL
SELECT 'constraint', c.relname || '.' || k.conname, k.contype::text,
       pg_get_constraintdef(k.oid), ''
  FROM pg_constraint k JOIN pg_class c ON c.oid = k.conrelid
  JOIN pg_namespace n ON n.oid = c.relnamespace
 WHERE n.nspname = 'mission_control'
UNION ALL
SELECT 'proc', p.proname, pg_get_functiondef(p.oid), pg_get_userbyid(p.proowner),
       coalesce(p.proacl::text, '')
  FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
 WHERE n.nspname = 'mission_control'
UNION ALL
SELECT 'policy', tablename || '.' || policyname, cmd || ' ' || permissive || ' ' || roles::text,
       coalesce(qual, ''), coalesce(with_check, '')
  FROM pg_policies WHERE schemaname = 'mission_control'
UNION ALL
SELECT 'role', r.rolname,
       concat_ws(' ', r.rolsuper, r.rolinherit, r.rolcreaterole, r.rolcreatedb, r.rolcanlogin,
                 r.rolreplication, r.rolbypassrls, r.rolconnlimit),
       coalesce((SELECT string_agg(g.rolname || ':' || m.inherit_option || ':' || m.set_option
                                   || ':' || m.admin_option, ',' ORDER BY g.rolname)
                   FROM pg_auth_members m JOIN pg_roles g ON g.oid = m.roleid
                  WHERE m.member = r.oid), ''),
       coalesce((SELECT string_agg(u.rolname || ':' || m.inherit_option || ':' || m.set_option
                                   || ':' || m.admin_option, ',' ORDER BY u.rolname)
                   FROM pg_auth_members m JOIN pg_roles u ON u.oid = m.member
                  WHERE m.roleid = r.oid), '')
  FROM pg_roles r WHERE r.rolname = ANY(%s)
ORDER BY 1, 2
"""


def say(line: str) -> None:
    print(line, file=sys.stderr, flush=True)


def read_catalog_fingerprint(connection: psycopg.Connection) -> str:
    """The SHA-256 of what an install could change (FINGERPRINT)."""
    rows = connection.execute(FINGERPRINT, ([*OWNING_ROLES, *LOGINS],)).fetchall()
    return hashlib.sha256(repr(rows).encode()).hexdigest()


def find_version_before(root: Path, version: str) -> str | None:
    """The highest version of `versions/` below `version` with the same first number."""
    wanted = parse_version(version)
    earlier = [
        v
        for v in list_versions(root / "versions")
        if parse_version(v) < wanted and parse_version(v)[0] == wanted[0]
    ]
    return earlier[-1] if earlier else None


def prove_generated(generated: Path) -> list[str]:
    """`prove --generated <folder>`: install the folder, run the contract check, return its
    lines."""
    root = generated.parent
    sources = read_sources(root)
    version = read_source_version(root)
    with disposable_database(generated) as connection:
        # The install and the check share one transaction, rolled back at the end: roles are the
        # cluster's, and a planted package that changes one (no_bypass) leaves nothing behind.
        with connection.transaction(force_rollback=True):
            install_from(connection, {}, generated, version)
            return run_check(connection, sources)


def prove(generated: Path, version: str, sources_root: Path) -> list[str]:
    """The whole proof of a version. Returns the lines that fail it; none when it passes."""
    sources = read_sources(sources_root)
    with disposable_database(sources_root) as connection:
        install_from(connection, {}, generated, version)
        lines = run_check(connection, sources)
        if lines:
            return lines
        say(f"prove: {version} installed on a disposable database; the contract check passes")
        before = read_catalog_fingerprint(connection)
        if install_from(connection, {}, generated, version) != "unchanged":
            return [f"prove: a second install of {version} installed again"]
        if read_catalog_fingerprint(connection) != before:
            return [f"prove: a second install of {version} changed the schema or the roles"]
        say(f"prove: a second install of {version} changed nothing")
        earlier = find_version_before(sources_root, version)
        if earlier is None:
            say(f"prove: no version is before {version}; no refusal to try")
            return []
        try:
            install_from(connection, {}, sources_root / "versions" / earlier, earlier)
        except SchemaVersionError as refused:
            if refused.held != version or refused.asked != earlier:
                return [f"prove: the refusal of {earlier} named {refused.held} and {refused.asked}"]
            say(f"prove: {earlier} was refused: {refused}")
            return []
        return [f"prove: {earlier} was installed over {version}, and must be refused"]
