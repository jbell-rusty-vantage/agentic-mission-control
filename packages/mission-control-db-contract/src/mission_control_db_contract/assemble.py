"""`roles.sql` and `schema.sql`, assembled from the sources (specification 02, 8; 01, 8).

The order of `schema.sql` is fixed, so that two cuts of the same sources give the same bytes: the
tables, a referenced table first and then name order, each with its row-level security, its policies
and its tenant foreign key; the internal functions, then the contract functions, in name order, each
followed by the revoke from PUBLIC; then the grants, login by login in 01's order, then
`mc_installation`'s, object by object. Each statement is preceded by `-- role: mc_owner` or
`-- role: mc_installation`, the role `install` takes before it runs it.
"""

from __future__ import annotations

from mission_control_db_contract.errors import ContractError
from mission_control_db_contract.sources import (
    LOGINS,
    OWNING_ROLES,
    TENANT_POLICY_ROLES,
    Function,
    Sources,
    Table,
)

HEADER = "-- role: "
POLICY_FUNCTION = "current_tenant"


def _format_statement(role: str, text: str) -> str:
    return f"{HEADER}{role}\n{text.strip()}\n"


def _strip_comment_head(text: str) -> str:
    """A source file's statements without its leading comment lines (the header is the tool's)."""
    lines = text.strip().splitlines()
    while lines and lines[0].startswith("--"):
        lines.pop(0)
    return "\n".join(lines).strip()


def assemble_roles() -> str:
    """The two owning roles and the seven logins, with no password, each made only when missing."""
    parts = [
        "-- The roles of the schema mission_control (01, section 8), created only when missing.\n"
    ]
    for role in OWNING_ROLES:
        parts.append(_create_role(role, "NOLOGIN"))
    for login in LOGINS:
        parts.append(_create_role(login, "LOGIN"))
    return "".join(parts)


def _create_role(role: str, login: str) -> str:
    return (
        "DO $$ BEGIN\n"
        f"  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN\n"
        f"    CREATE ROLE {role} {login} NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS"
        " NOINHERIT NOREPLICATION;\n"
        "  END IF;\n"
        "END $$;\n"
    )


def _list_policies(table: Table) -> list[str]:
    qualified = f"mission_control.{table.name}"
    statements = [
        f"ALTER TABLE {qualified} ENABLE ROW LEVEL SECURITY;",
        f"ALTER TABLE {qualified} FORCE ROW LEVEL SECURITY;",
    ]
    if table.scope == "tenant":
        column = "id" if table.name == "tenant" else "tenant_id"
        statements.append(
            f"CREATE POLICY tenant_isolation ON {qualified} FOR ALL\n"
            f"  TO {', '.join(TENANT_POLICY_ROLES)}\n"
            f"  USING ({column} = mission_control.current_tenant())\n"
            f"  WITH CHECK ({column} = mission_control.current_tenant());"
        )
    statements.append(
        f"CREATE POLICY installation_scope ON {qualified} FOR ALL\n"
        "  TO mc_installation\n"
        "  USING (true) WITH CHECK (true);"
    )
    return statements


def _add_tenant_key(table: Table) -> str:
    """The table's CREATE TABLE, with the generated tenant foreign key as its last constraint.

    The key is written into the CREATE TABLE and not added after it: ALTER TABLE ... ADD CONSTRAINT
    validates by a scan that meets `tenant`'s forced policy, which calls current_tenant() with no
    tenant bound (02's BUILD-QUESTIONS.md, entry 12)."""
    text = _strip_comment_head(table.text)
    if table.scope != "tenant" or table.name == "tenant":
        return text
    head, separator, rest = text.partition("\n);")
    if not separator:
        raise ContractError(f"{table.path}: its CREATE TABLE does not end with a line ');'")
    key = (
        f",\n  CONSTRAINT {table.name}_tenant_id_fkey FOREIGN KEY (tenant_id)"
        " REFERENCES mission_control.tenant (id)"
    )
    return f"{head}{key}{separator}{rest}"


def _choose_owner(function: Function) -> str:
    return "mc_installation" if function.scope == "installation" else "mc_owner"


def assemble_schema(sources: Sources) -> str:
    """Every statement of the sources, in the order of the cut, each under its role header."""
    parts: list[str] = []
    # The policies name current_tenant(), so it is created before the first table: the one change
    # to 02's order (02's BUILD-QUESTIONS.md, entry 12).
    first = [f for f in sources.functions if f.name == POLICY_FUNCTION]
    for function in first:
        parts.append(_format_statement("mc_owner", _strip_comment_head(function.text)))
        parts.append(
            _format_statement(
                "mc_owner",
                f"REVOKE EXECUTE ON FUNCTION mission_control.{function.name} FROM PUBLIC;",
            )
        )
    for table in sources.tables:
        parts.append(_format_statement("mc_owner", _add_tenant_key(table)))
        for statement in _list_policies(table):
            parts.append(_format_statement("mc_owner", statement))
    rest = [f for f in sources.functions if f.name != POLICY_FUNCTION]
    ordered = sorted((f for f in rest if f.internal), key=lambda f: f.name)
    ordered += sorted((f for f in rest if not f.internal), key=lambda f: f.name)
    for function in ordered:
        role = _choose_owner(function)
        parts.append(_format_statement(role, _strip_comment_head(function.text)))
        parts.append(
            _format_statement(
                role, f"REVOKE EXECUTE ON FUNCTION mission_control.{function.name} FROM PUBLIC;"
            )
        )
    by_name = sorted(sources.functions, key=lambda f: f.name)
    for login in LOGINS:
        for function in by_name:
            if login in function.logins:
                parts.append(_format_statement(
                    _choose_owner(function),
                    f"GRANT EXECUTE ON FUNCTION mission_control.{function.name} TO {login};",
                ))  # fmt: skip
        for read_table in sorted({t for r in sources.reads if login in r.logins for t in r.tables}):
            parts.append(
                _format_statement(
                    "mc_owner", f"GRANT SELECT ON mission_control.{read_table} TO {login};"
                )
            )
    for granted_table, privileges in sorted(list_installation_privileges(sources).items()):
        listed = ", ".join(p.upper() for p in sorted(privileges))
        parts.append(
            _format_statement(
                "mc_owner",
                f"GRANT {listed} ON mission_control.{granted_table} TO mc_installation;",
            )
        )
    return "-- The schema mission_control, in the order of the cut (02, section 8).\n" + "".join(
        parts
    )


def list_installation_privileges(sources: Sources) -> dict[str, set[str]]:
    """What mc_installation holds on each table: the installation functions' Reads and Writes
    (rule 5)."""
    held: dict[str, set[str]] = {}
    for function in sources.functions:
        if function.scope != "installation":
            continue
        for table in function.reads:
            held.setdefault(table, set()).add("select")
        for table, verbs in function.writes.items():
            held.setdefault(table, set()).update(verbs)
    return held


def split_statements(schema_sql: str) -> list[tuple[str, str]]:
    """Each statement of a schema.sql with the role its header names, in order."""
    statements: list[tuple[str, str]] = []
    role: str | None = None
    lines: list[str] = []
    for line in schema_sql.replace("\r\n", "\n").splitlines():
        if line.startswith(HEADER):
            if role is not None:
                statements.append((role, "\n".join(lines).strip()))
            role, lines = line[len(HEADER) :].strip(), []
        elif role is not None:
            lines.append(line)
    if role is not None:
        statements.append((role, "\n".join(lines).strip()))
    for role_named, _ in statements:
        if role_named not in OWNING_ROLES:
            raise ContractError(f"schema.sql: a header names {role_named}, not an owning role")
    return statements
