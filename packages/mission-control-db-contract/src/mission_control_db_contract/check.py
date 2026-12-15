"""The contract check of specification 01, section 8: eight rules over PostgreSQL's own
catalogs.

It reads a database built by a fresh install and returns one line for each thing that breaks a
rule, `contract.<rule>: <object>: <what is wrong>`, in the order of the rules: `tenant_policies`,
`installation_tables`, `no_write_grant`, `exact_grants`, `function_owner`, `no_bypass`,
`tenant_key` and `schema_owner`. What the grants must be is generated from the package's
`declarations.toml`; the closed lists of installation tables and installation-scoped functions are
01's, below, and each later specification adds its own rows to them.
"""

from __future__ import annotations

import re
from dataclasses import replace

import psycopg

from mission_control_db_contract.assemble import list_installation_privileges
from mission_control_db_contract.sources import LOGINS, OWNING_ROLES, TENANT_POLICY_ROLES, Sources

RULES = (
    "tenant_policies", "installation_tables", "no_write_grant", "exact_grants",
    "function_owner", "no_bypass", "tenant_key", "schema_owner",
)  # fmt: skip

# 01, section 8: "The closed list of installation tables" and "of installation-scoped functions".
INSTALLATION_TABLES = frozenset({"work_capacity"})
INSTALLATION_FUNCTIONS = frozenset({
    "find_ceremony_person", "issue_person_enrolment",
    "update_person_operations", "update_person_catalog", "enable_agent_subscription",
    "extend_agent_catalog",
    "contract_version", "create_tenant", "find_principal", "put_principal",
    "put_scoped_principal", "tenant_application", "report_capacity", "read_capacity",
    # 10: the exit serves every tenant's sandboxes and learns the tenant from its caller's address.
    "read_sandbox_exit",
})  # fmt: skip
WRITE_PRIVILEGES = ("INSERT", "UPDATE", "DELETE", "TRUNCATE")
SEARCH_PATH = "search_path=mission_control, pg_temp"


def _normalize(expression: str | None) -> str:
    """A policy expression as pg_get_expr prints it, without qualification, parentheses or
    spaces."""
    if expression is None:
        return ""
    return re.sub(r"[\s()]", "", expression.replace("mission_control.", ""))


def _format_line(rule: str, name: str, what: str) -> str:
    return f"contract.{rule}: {name}: {what}"


def run_install_check(
    connection: psycopg.Connection, sources: Sources, requested: str
) -> list[str]:
    """Check the explicit install target against its own grant set.

    Remove only declarations introduced after the requested archive. This also
    derives the historical table grants from the matching installer functions.
    The server's actual grants never determine which privileges are expected.
    """
    absent: set[str] = set()
    if requested in {"2.1.0", "2.1.1", "2.1.2", "2.1.3", "2.1.4"}:
        absent.add("request_effect_probe")
    if absent or requested in {"2.1.5", "2.1.6"}:
        absent.add("request_agent_retry")
    if absent or requested in {"2.1.7", "2.1.8"}:
        absent.add("set_launch_delegation")
    if requested.startswith("2.1."):
        absent.update(("read_run_subscription", "enable_agent_subscription"))
    if requested.startswith("2.1.") or requested == "2.2.0":
        absent.add("extend_agent_catalog")
    functions = tuple(f for f in sources.functions if f.name not in absent)
    return run_check(connection, replace(sources, functions=functions))


def run_check(connection: psycopg.Connection, sources: Sources) -> list[str]:
    """Every line of the eight rules on the connection's database; none when it passes."""
    lines: list[str] = []
    tables = {
        name: (rls, force)
        for name, rls, force in connection.execute(
            "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity FROM pg_class c"
            " JOIN pg_namespace n ON n.oid = c.relnamespace"
            " WHERE n.nspname = 'mission_control' AND c.relkind IN ('r', 'p') ORDER BY c.relname"
        ).fetchall()
    }
    columns: dict[str, set[str]] = {}
    for table, column in connection.execute(
        # pg_attribute and not information_schema, which hides the columns of a table the reading
        # role holds no privilege on: the admin role reads the check and holds none.
        "SELECT c.relname, a.attname FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid"
        " JOIN pg_namespace n ON n.oid = c.relnamespace"
        " WHERE n.nspname = 'mission_control' AND a.attnum > 0 AND NOT a.attisdropped"
    ).fetchall():
        columns.setdefault(table, set()).add(column)
    policies: dict[str, dict[str, tuple[str, frozenset[str], str, str]]] = {}
    for table, name, command, roles, qual, check in connection.execute(
        "SELECT tablename, policyname, cmd, roles::text[], qual, with_check FROM pg_policies"
        " WHERE schemaname = 'mission_control'"
    ).fetchall():
        policies.setdefault(table, {})[name] = (
            command,
            frozenset(roles),
            _normalize(qual),
            _normalize(check),
        )
    tenant_tables = sorted(
        t for t in tables if t == "tenant" or "tenant_id" in columns.get(t, set())
    )
    other_tables = sorted(t for t in tables if t not in tenant_tables)

    # 1. tenant_policies
    installation_policy = ("ALL", frozenset({"mc_installation"}), "true", "true")
    for table in tenant_tables:
        rls, force = tables[table]
        if not (rls and force):
            lines.append(
                _format_line(
                    "tenant_policies", table, "row-level security is not enabled and forced"
                )
            )
        column = "id" if table == "tenant" else "tenant_id"
        clause = f"{column}=current_tenant"
        wanted = {
            "tenant_isolation": ("ALL", frozenset(TENANT_POLICY_ROLES), clause, clause),
            "installation_scope": installation_policy,
        }
        held = policies.get(table, {})
        for name in sorted(set(held) | set(wanted)):
            if name not in wanted:
                lines.append(_format_line("tenant_policies", table, f"a third policy {name}"))
            elif name not in held:
                lines.append(_format_line("tenant_policies", table, f"no policy {name}"))
            elif held[name] != wanted[name]:
                lines.append(
                    _format_line(
                        "tenant_policies", table, f"policy {name} has another role or expression"
                    )
                )

    # 2. installation_tables
    for table in other_tables:
        if table not in INSTALLATION_TABLES:
            lines.append(
                _format_line(
                    "installation_tables", table, "not in the closed list of installation tables"
                )
            )
        rls, force = tables[table]
        if not (rls and force):
            lines.append(
                _format_line(
                    "installation_tables", table, "row-level security is not enabled and forced"
                )
            )
        held = policies.get(table, {})
        if set(held) != {"installation_scope"} or held["installation_scope"] != installation_policy:
            lines.append(
                _format_line(
                    "installation_tables", table, "its policies are not installation_scope alone"
                )
            )

    # The table grants, as (grantee, table, privilege); PUBLIC is the grantee "PUBLIC".
    table_grants = {
        (grantee, table, privilege)
        for grantee, table, privilege in connection.execute(
            "SELECT CASE WHEN a.grantee = 0 THEN 'PUBLIC' ELSE pg_get_userbyid(a.grantee) END,"
            " c.relname, a.privilege_type FROM pg_class c"
            " JOIN pg_namespace n ON n.oid = c.relnamespace"
            " CROSS JOIN LATERAL aclexplode(c.relacl) a"
            " WHERE n.nspname = 'mission_control' AND c.relkind IN ('r', 'p')"
            " AND a.grantee <> c.relowner"
        ).fetchall()
    }
    function_grants = {
        (grantee, function)
        for grantee, function in connection.execute(
            "SELECT CASE WHEN a.grantee = 0 THEN 'PUBLIC' ELSE pg_get_userbyid(a.grantee) END,"
            " p.proname"
            " FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace"
            " CROSS JOIN LATERAL aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) a"
            " WHERE n.nspname = 'mission_control' AND a.grantee <> p.proowner"
            " AND a.privilege_type = 'EXECUTE'"
        ).fetchall()
    }

    # 3. no_write_grant
    for grantee, table, privilege in sorted(table_grants):
        if grantee in LOGINS and privilege in WRITE_PRIVILEGES:
            lines.append(_format_line("no_write_grant", table, f"{grantee} holds {privilege}"))
        elif grantee in LOGINS and table in other_tables:
            lines.append(
                _format_line(
                    "no_write_grant", table, f"{grantee} holds {privilege} on an installation table"
                )
            )
        elif grantee == "PUBLIC":
            lines.append(_format_line("no_write_grant", table, f"PUBLIC holds {privilege}"))
    for grantee, function in sorted(function_grants):
        if grantee == "PUBLIC":
            lines.append(_format_line("no_write_grant", function, "PUBLIC holds EXECUTE"))

    # 4. exact_grants
    schema_usage = {
        grantee
        for (grantee,) in connection.execute(
            "SELECT pg_get_userbyid(a.grantee) FROM pg_namespace n"
            " CROSS JOIN LATERAL aclexplode(n.nspacl) a"
            " WHERE n.nspname = 'mission_control' AND a.privilege_type = 'USAGE'"
        ).fetchall()
    }
    for login in LOGINS:
        if login not in schema_usage:
            lines.append(
                _format_line("exact_grants", login, "no USAGE on the schema mission_control")
            )
    wanted_execute = {(login, f.name) for f in sources.functions for login in f.logins}
    held_execute = {(g, f) for g, f in function_grants if g in LOGINS}
    for login, function in sorted(held_execute - wanted_execute):
        lines.append(
            _format_line("exact_grants", function, f"{login} holds EXECUTE it is not declared")
        )
    for login, function in sorted(wanted_execute - held_execute):
        lines.append(
            _format_line("exact_grants", function, f"{login} lacks the EXECUTE it is declared")
        )
    wanted_select = {(login, t) for r in sources.reads for login in r.logins for t in r.tables}
    held_select = {(g, t) for g, t, p in table_grants if g in LOGINS and p == "SELECT"}
    for login, table in sorted(held_select - wanted_select):
        lines.append(_format_line("exact_grants", table, f"{login} holds SELECT no read declares"))
    for login, table in sorted(wanted_select - held_select):
        lines.append(
            _format_line("exact_grants", table, f"{login} lacks the SELECT its reads declare")
        )
    wanted_installation = {
        (t, p.upper())
        for t, privileges in list_installation_privileges(sources).items()
        for p in privileges
    }
    held_installation = {(t, p) for g, t, p in table_grants if g == "mc_installation"}
    for table, privilege in sorted(held_installation - wanted_installation):
        lines.append(
            _format_line(
                "exact_grants", table, f"mc_installation holds {privilege} no line declares"
            )
        )
    for table, privilege in sorted(wanted_installation - held_installation):
        lines.append(
            _format_line(
                "exact_grants", table, f"mc_installation lacks the {privilege} its lines declare"
            )
        )

    # 5. function_owner
    for function, owner, definer, config in connection.execute(
        "SELECT p.proname, pg_get_userbyid(p.proowner), p.prosecdef, p.proconfig FROM pg_proc p"
        " JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = 'mission_control'"
        " ORDER BY p.proname"
    ).fetchall():
        if not definer:
            lines.append(_format_line("function_owner", function, "not SECURITY DEFINER"))
        if SEARCH_PATH not in (config or []):
            lines.append(
                _format_line(
                    "function_owner", function, "its search_path is not mission_control, pg_temp"
                )
            )
        listed = function in INSTALLATION_FUNCTIONS
        if listed and owner != "mc_installation":
            lines.append(_format_line(
                "function_owner", function,
                f"owned by {owner} and in the closed list of installation-scoped functions",
            ))  # fmt: skip
        elif not listed and owner != "mc_owner":
            lines.append(_format_line(
                "function_owner", function,
                f"owned by {owner} and not in the closed list of installation-scoped functions",
            ))  # fmt: skip

    # 6. no_bypass
    nine = (*OWNING_ROLES, *LOGINS)
    for role, superuser, bypass, login in connection.execute(
        "SELECT rolname, rolsuper, rolbypassrls, rolcanlogin FROM pg_roles"
        " WHERE rolname = ANY(%s) ORDER BY rolname",
        (list(nine),),
    ).fetchall():
        if superuser:
            lines.append(_format_line("no_bypass", role, "is a superuser"))
        if bypass:
            lines.append(_format_line("no_bypass", role, "bypasses row-level security"))
        if role in OWNING_ROLES and login:
            lines.append(_format_line("no_bypass", role, "can log in"))

    # 7. tenant_key
    keyed = (
        {
            table
            for (table,) in connection.execute(
                "SELECT r.relname FROM pg_constraint c JOIN pg_class r ON r.oid = c.conrelid"
                " WHERE c.contype = 'f' AND c.confrelid = (SELECT t.oid FROM pg_class t"
                "   JOIN pg_namespace n ON n.oid = t.relnamespace"
                "   WHERE n.nspname = 'mission_control' AND t.relname = 'tenant')"
                " AND (SELECT array_agg(a.attname::text ORDER BY a.attname) FROM pg_attribute a"
                "      WHERE a.attrelid = c.conrelid AND a.attnum = ANY(c.conkey))"
                " = ARRAY['tenant_id']"
                " AND (SELECT array_agg(a.attname::text) FROM pg_attribute a"
                "      WHERE a.attrelid = c.confrelid AND a.attnum = ANY(c.confkey)) = ARRAY['id']"
            ).fetchall()
        }
        if "tenant" in tables
        else set()
    )
    for table in tenant_tables:
        if table != "tenant" and table not in keyed:
            lines.append(
                _format_line(
                    "tenant_key",
                    table,
                    "no foreign key from tenant_id to mission_control.tenant (id)",
                )
            )
    for table in sorted(tables):
        if table != "tenant" and "application" in columns.get(table, set()):
            lines.append(
                _format_line("tenant_key", table, "a column application on a table but tenant")
            )

    # 8. schema_owner
    row = connection.execute(
        "SELECT pg_get_userbyid(nspowner) FROM pg_namespace WHERE nspname = 'mission_control'"
    ).fetchone()
    if row is None:
        lines.append(_format_line("schema_owner", "mission_control", "the schema does not exist"))
    else:
        if row[0] != "mc_owner":
            lines.append(_format_line("schema_owner", "mission_control", f"owned by {row[0]}"))
        for (grantee,) in connection.execute(
            "SELECT CASE WHEN a.grantee = 0 THEN 'PUBLIC' ELSE pg_get_userbyid(a.grantee) END"
            " FROM pg_namespace n CROSS JOIN LATERAL aclexplode(n.nspacl) a"
            " WHERE n.nspname = 'mission_control' AND a.privilege_type = 'CREATE'"
            " AND a.grantee <> n.nspowner ORDER BY 1"
        ).fetchall():
            lines.append(_format_line("schema_owner", "mission_control", f"{grantee} holds CREATE"))
    return lines
