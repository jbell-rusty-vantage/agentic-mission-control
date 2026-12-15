"""Transactional upgrade preserving historical submissions and accepted heads.

2.1.0 also renames the operations (PROPOSAL decision 13): for each tenant that exists at the
upgrade it writes the name history `operation_rename`, rewrites every stored grant (recording
each person's change in `person_grant_revision`) and every pending staged act, and leaves the
audit rows as they were written. A function whose arguments changed loses its old overloads,
and its revoke and grants are run again, so no overload is left that PUBLIC may execute.
"""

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

TARGET = "2.2.1"
EARLIER = {
    "1.0.0",
    "1.1.0",
    "1.1.1",
    "1.1.2",
    "1.1.3",
    "1.1.4",
    "1.1.5",
    "1.6.0",
    "1.6.1",
    "1.6.2",
    "1.6.3",
    "1.6.4",
    "1.6.5",
    "1.6.6",
    "1.6.7",
    "1.6.8",
    "1.6.9",
    "1.6.10",
    "1.6.11",
    "1.6.12",
    "1.6.13",
    "1.6.14",
    "1.6.15",
    "1.6.16",
    "1.6.17",
    "1.6.18",
    "1.6.19",
    "1.6.20",
    "1.6.21",
    "1.6.22",
    "1.6.23",
    "1.6.24",
    "1.6.25",
    "1.6.26",
    "1.6.27",
    "1.6.28",
    "1.6.29",
    "1.6.30",
    "1.6.31",
    "1.6.32",
    "1.6.33",
    "1.6.34",
    "1.6.35",
    "1.6.36",
    "1.6.37",
    "1.6.38",
    "1.6.39",
    "1.6.40",
    "1.6.41",
    "1.6.42",
    "1.6.43",
    "1.6.44",
    "1.6.45",
    "1.6.46",
    "1.6.47",
    "1.6.48",
    "1.6.49",
    "1.6.50",
    "1.6.51",
    "1.6.52",
    "1.6.53",
    "1.6.54",
    "1.6.55",
    "2.0.0",
    "2.0.1",
    "2.1.0",
    "2.1.1",
    "2.1.2",
    "2.1.3",
    "2.1.4",
    "2.1.5",
    "2.1.6",
    "2.1.7",
    "2.1.8",
    "2.1.9",
    "2.1.10",
    "2.2.0",
}

# The operations 2.1.0 renames, today's name to the domain name (PROPOSAL section 3). `check` folds
# into `workflow_compose`, which always ran it (decision 10).
# tests/checks/test_operation_rename_rows.py holds this tuple to the operation specs.
RENAMED_IN_2_1_0: tuple[tuple[str, str], ...] = (
    ("accept_command", "control_command"),
    ("apply_request_answer", "control_answer"),
    ("approve", "launch_approve"),
    ("approve_definitions", "catalog_approve_tools"),
    ("archive_secret", "access_secret_archive"),
    ("begin_takeover", "control_takeover_begin"),
    ("change_workflow_right", "access_workflow_right"),
    ("check", "workflow_compose"),
    ("choose_line", "control_fork_choose"),
    ("compare_lines", "control_fork_compare"),
    ("compose", "workflow_compose"),
    ("configure_run_budget_policy", "control_budget"),
    ("describe", "catalog_describe"),
    ("edit_output", "control_edit_output"),
    ("extend_container_limit", "control_extend_limit"),
    ("find", "catalog_find"),
    ("fit", "workflow_fit"),
    ("fork_at_point", "control_fork_start"),
    ("inspect_takeover", "control_takeover_show"),
    ("list_entries", "run_entries"),
    ("list_items", "catalog_list"),
    ("list_secrets", "access_secret_list"),
    ("list_units", "run_units"),
    ("open", "run_entry"),
    ("orient", "catalog_orient"),
    ("prepare_fork", "control_fork_prepare"),
    ("prepare_review_edit", "control_review_edit"),
    ("preview_review_control", "control_review_preview"),
    ("publish_workflow", "workflow_publish"),
    ("put_item", "catalog_put"),
    ("put_secret", "access_secret_put"),
    ("read_command", "control_command_show"),
    ("read_money_account", "run_spend"),
    ("read_output_body", "run_output_body"),
    ("read_output_revision", "run_output"),
    ("read_run_feed", "run_feed"),
    ("read_stage_hold", "run_hold"),
    ("read_task_round", "run_round"),
    ("register_context_file", "control_add_context"),
    ("request_act", "access_request"),
    ("resolve_review", "control_review_resolve"),
    ("retire_item", "catalog_retire"),
    ("return_takeover", "control_takeover_return"),
    ("revoke_approval", "launch_revoke_approval"),
    ("revoke_item", "catalog_revoke"),
    ("revoke_principal", "access_revoke_principal"),
    ("set_host_ceiling", "access_host_ceiling_set"),
    ("set_record_grant", "access_record_grant"),
    ("show_act", "access_act_show"),
    ("show_approval", "launch_approval"),
    ("show_host_ceiling", "access_host_ceiling_show"),
    ("show_item", "catalog_show"),
    ("show_launch_plan", "launch_plan"),
    ("show_run", "run_show"),
    ("show_status", "system_status"),
    ("start", "launch_start"),
    ("stop_run", "control_stop"),
    ("submit", "launch_submit"),
    ("validate", "workflow_validate"),
)
RENAMED_IN = "2.1.0"
# The one operation that accepts commands: what a command accepted before 2.1.0 was accepted under.
COMMAND_OPERATION = dict(RENAMED_IN_2_1_0)["accept_command"]
FUNCTION_HEAD = "CREATE FUNCTION mission_control."


def _statements(folder: Path, version: str) -> list[tuple[str, str]]:
    return split_statements((folder / version / "schema.sql").read_text(encoding="utf-8"))


def read_argument_types(statement: str) -> tuple[str, list[str]]:
    """The function a `CREATE FUNCTION mission_control.<name>(...)` statement makes, and the type
    of each of its arguments, as written."""
    head = statement[len(FUNCTION_HEAD) :]
    name, _, rest = head.partition("(")
    depth, current, arguments = 0, "", []
    for character in rest:
        if character == "(":
            depth += 1
        elif character == ")":
            if depth == 0:
                break
            depth -= 1
        if character == "," and depth == 0:
            arguments.append(current)
            current = ""
        else:
            current += character
    arguments.append(current)
    types = [argument.split(None, 1)[1].split(" DEFAULT ")[0].strip()
             for argument in arguments if argument.strip()]  # fmt: skip
    return name.strip(), types


def drop_changed_overloads(
    connection: psycopg.Connection, statements: list[tuple[str, str]]
) -> set[str]:
    """Drop every held overload of a target function whose argument types differ from the
    target's, so the replay makes the function once. Returns the names dropped, whose revoke and
    grants the replay must run again."""
    dropped: set[str] = set()
    for role, statement in statements:
        # proargtypes is a zero-based vector: unnested, it compares with a one-based array.
        if not statement.startswith(FUNCTION_HEAD):
            continue
        name, types = read_argument_types(statement)
        stale = connection.execute(
            """SELECT p.oid::regprocedure::text FROM pg_proc p
               WHERE p.pronamespace = 'mission_control'::regnamespace AND p.proname = %s
                 AND ARRAY(SELECT a FROM unnest(p.proargtypes::oid[]) WITH ORDINALITY u(a, n)
                           ORDER BY n) IS DISTINCT FROM %s::text[]::regtype[]::oid[]""",
            (name, types),
        ).fetchall()
        for (signature,) in stale:
            connection.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(role)))
            connection.execute(sql.SQL("DROP FUNCTION {}").format(sql.SQL(signature)))
            dropped.add(name)
    return dropped


def regrants(statement: str, dropped: set[str]) -> bool:
    """True for the revoke or a grant of a function the upgrade dropped and makes again."""
    return any(
        statement.startswith(
            (f"REVOKE EXECUTE ON FUNCTION mission_control.{name} ",
             f"GRANT EXECUTE ON FUNCTION mission_control.{name} ")
        )
        for name in dropped
    )  # fmt: skip


def rename_operations(connection: psycopg.Connection, tenant: object) -> None:
    """2.1.0's data steps for one tenant, as `mc_owner` with `mc.tenant_id` set: the name
    history, each grant in the new names (a person's change recorded), pending staged acts, and
    the operation of commands accepted before. Audit rows keep the names of their day."""
    old_names = [old for old, _ in RENAMED_IN_2_1_0]
    new_names = [new for _, new in RENAMED_IN_2_1_0]
    connection.execute(
        """INSERT INTO mission_control.operation_rename (tenant_id, old_name, new_name, renamed_in)
           SELECT %s, o, n, %s FROM unnest(%s::text[], %s::text[]) AS t(o, n)
           ON CONFLICT DO NOTHING""",
        (tenant, RENAMED_IN, old_names, new_names),
    )
    # Code-point order (COLLATE "C") is Python's sorted(), what the installer sends.
    connection.execute(
        """WITH renamed AS (
             SELECT p.id, p.kind, p.operations AS old_operations,
               ARRAY(SELECT DISTINCT coalesce(r.new_name, op) COLLATE "C" AS name
                     FROM unnest(p.operations) op
                     LEFT JOIN mission_control.operation_rename r
                       ON r.tenant_id = p.tenant_id AND r.old_name = op
                     ORDER BY name) AS new_operations
             FROM mission_control.principal p
             WHERE p.tenant_id = %(tenant)s AND p.operations IS NOT NULL
           ), changed AS (
             SELECT * FROM renamed WHERE old_operations IS DISTINCT FROM new_operations
           ), revised AS (
             INSERT INTO mission_control.person_grant_revision
               (tenant_id, person, old_operations, new_operations)
             SELECT %(tenant)s, id, old_operations, new_operations FROM changed
             WHERE kind = 'person'
           )
           UPDATE mission_control.principal p SET operations = c.new_operations
           FROM changed c WHERE p.id = c.id""",
        {"tenant": tenant},
    )
    connection.execute(
        """UPDATE mission_control.person_page_act a SET operation = r.new_name
           FROM mission_control.operation_rename r
           WHERE a.tenant_id = %s AND r.tenant_id = a.tenant_id AND r.old_name = a.operation
             AND a.reply IS NULL AND a.expires_at > now()""",
        (tenant,),
    )
    connection.execute(
        """UPDATE mission_control.addressed_command SET operation = %s
           WHERE tenant_id = %s AND operation IS NULL""",
        (COMMAND_OPERATION, tenant),
    )


def _upgrade_record_change(connection: psycopg.Connection) -> bool:
    """Preserve prior descriptors. Only new batches know the two optional fields."""
    row = connection.execute("SELECT to_regclass('mission_control.record_change')").fetchone()
    if row is None or row[0] is None:
        return False
    connection.execute("""ALTER TABLE mission_control.record_change
        ADD COLUMN opened_filled boolean, ADD COLUMN withdrawn_kinds text[]""")
    connection.execute("""CREATE INDEX record_change_withdrawal
        ON mission_control.record_change (run_id, position) WHERE withdrawn_kinds IS NOT NULL""")
    return True


def _subscription_ddl(role: str, statement: str) -> bool:
    """Limit the new relations and ACLs to the reviewed subscription objects."""
    if role == "mc_installation":
        return statement in {
            "REVOKE EXECUTE ON FUNCTION mission_control.enable_agent_subscription FROM PUBLIC;",
            "REVOKE EXECUTE ON FUNCTION mission_control.extend_agent_catalog FROM PUBLIC;",
        }
    return statement in {
        "GRANT INSERT ON mission_control.agent_catalog_revision TO mc_installation;",
        "GRANT INSERT, SELECT ON mission_control.agent_subscription_revision TO mc_installation;",
        "GRANT INSERT ON mission_control.agent_subscription_revision TO mc_installation;",
        "REVOKE EXECUTE ON FUNCTION mission_control.subscription_cursor FROM PUBLIC;",
        "REVOKE EXECUTE ON FUNCTION mission_control.subscription_audience FROM PUBLIC;",
        "REVOKE EXECUTE ON FUNCTION mission_control.read_run_subscription FROM PUBLIC;",
        "GRANT EXECUTE ON FUNCTION mission_control.read_run_subscription TO mc_api;",
    } or any(
        statement.startswith(f"{prefix} mission_control.{table} ")
        for table in ("subscription_mark", "agent_subscription_revision", "agent_catalog_revision")
        for prefix in (
            "CREATE TABLE",
            "ALTER TABLE",
            "CREATE POLICY tenant_isolation ON",
            "CREATE POLICY installation_scope ON",
        )
    )


def _patch_functions(
    connection: psycopg.Connection, versions: Path, previous: set[tuple[str, str]]
) -> None:
    """Upgrade 2.1.x without replaying tenant grant renames or changing any principal."""
    recovery_acl = {
        "REVOKE EXECUTE ON FUNCTION mission_control.launch_delegation FROM PUBLIC;",
        "REVOKE EXECUTE ON FUNCTION mission_control.set_launch_delegation FROM PUBLIC;",
        "GRANT EXECUTE ON FUNCTION mission_control.set_launch_delegation TO mc_api;",
        "REVOKE EXECUTE ON FUNCTION mission_control.request_effect_probe FROM PUBLIC;",
        "GRANT EXECUTE ON FUNCTION mission_control.request_effect_probe TO mc_api;",
        "REVOKE EXECUTE ON FUNCTION mission_control.request_agent_retry FROM PUBLIC;",
        "GRANT EXECUTE ON FUNCTION mission_control.request_agent_retry TO mc_api;",
    }
    connection.execute("SET LOCAL ROLE mc_owner")
    connection.execute("GRANT CREATE ON SCHEMA mission_control TO mc_installation")
    existing_changes = not any(
        "CREATE TABLE mission_control.record_change (" in stmt and "withdrawn_kinds" in stmt
        for _, stmt in previous
    ) and _upgrade_record_change(connection)
    for role, statement in _statements(versions, TARGET):
        if (role, statement) in previous:
            continue
        if existing_changes and statement.startswith(
            "CREATE TABLE mission_control.record_change ("
        ):
            continue
        if (
            not statement.startswith("CREATE FUNCTION ")
            and not _subscription_ddl(role, statement)
            and not (role == "mc_owner" and statement in recovery_acl)
        ):
            raise ContractError(f"unexpected patch statement: {statement.splitlines()[0]}")
        connection.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(role)))
        connection.execute(statement.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1))
    connection.execute("SET LOCAL ROLE mc_owner")
    connection.execute("REVOKE CREATE ON SCHEMA mission_control FROM mc_installation")
    connection.execute("RESET ROLE")
    if read_held_version(connection) != TARGET:
        raise ContractError("function patch did not establish the requested version")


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
        if held.startswith(("2.1.", "2.2.")):
            _patch_functions(connection, versions, previous)
            return "upgraded"
        # 10's login mc_exit (1.6.55): made when missing, as roles.sql makes it on a new install.
        connection.execute("""DO $$ BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'mc_exit') THEN
              CREATE ROLE mc_exit LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS
                NOINHERIT NOREPLICATION;
            END IF;
          END $$""")
        connection.execute("SET LOCAL ROLE mc_owner")
        connection.execute("GRANT CREATE ON SCHEMA mission_control TO mc_installation")
        connection.execute("GRANT USAGE ON SCHEMA mission_control TO mc_exit")
        # 10's three audit outcomes (1.6.55): the table's CREATE is not rerun on an upgrade.
        connection.execute("""ALTER TABLE mission_control.audit_row
            DROP CONSTRAINT IF EXISTS audit_row_outcome_check,
            ADD CONSTRAINT audit_row_outcome_check CHECK (outcome IN ('sealed','approved',
              'declined',
              'revoked','started','principal_revoked','item_put','item_retired','item_revoked',
              'definitions_approved','secret_put','secret_archived',
              'host_ceiling_set','item_admitted'))""")
        # PostgreSQL names this two-column check unit_check on historical installs.
        # A clean 1.6.8 assigns that same name to a different check.
        for (name,) in connection.execute(
            "SELECT conname FROM pg_constraint WHERE conrelid='mission_control.unit'::regclass"
            " AND pg_get_constraintdef(oid)='CHECK ((stage = address))'"
        ):
            connection.execute(
                sql.SQL("ALTER TABLE mission_control.unit DROP CONSTRAINT {}").format(
                    sql.Identifier(name)
                )
            )
        connection.execute("""ALTER TABLE mission_control.unit
            DROP CONSTRAINT IF EXISTS unit_stage_check, DROP CONSTRAINT IF EXISTS unit_scope_check,
            ADD COLUMN IF NOT EXISTS expansion jsonb, ADD COLUMN IF NOT EXISTS item jsonb,
            ADD COLUMN IF NOT EXISTS product_hash text
              CHECK (product_hash ~ '^sha256:[0-9a-f]{64}$')""")
        connection.execute("SET LOCAL ROLE mc_installation")
        tenants = connection.execute("SELECT id FROM mission_control.tenant").fetchall()
        connection.execute("SET LOCAL ROLE mc_owner")
        for (tenant,) in tenants:
            connection.execute("SELECT set_config('mc.tenant_id', %s, true)", (str(tenant),))
            connection.execute("""UPDATE mission_control.unit u SET product_hash=c.graph_hash
                FROM mission_control.effective_run_configuration c WHERE c.run_id=u.run_id""")
        catalog = connection.execute(
            "SELECT to_regclass('mission_control.catalog_item')"
        ).fetchone()
        if catalog and catalog[0]:
            connection.execute("""ALTER TABLE mission_control.catalog_item
                DROP CONSTRAINT catalog_item_kind_check,
                ADD CHECK (kind IN ('schema','check','contract_profile','operator','effect',
                'rubric',
                'transfer_profile',
                'provider','model','workflow','skill','mcp_server','hook','plugin','instruction_part',
                'agent_profile','harness_profile','workflow_profile','content_type'))""")
        connection.execute("""ALTER TABLE mission_control.entry DROP CONSTRAINT entry_kind_check,
            ADD CONSTRAINT entry_kind_check CHECK (kind IN (
            'session_started','plan_delivered','model_call','message','tool_call','point','turn_ended',
            'provider_status','fault','output_submitted','output_refused','session_ended',
            'reasoning','shell','file_read','file_edit','web_search','web_read','knowledge_read',
            'knowledge_write','subagent_call','request','approval','addition','input_opened','skill_loaded',
            'memory_opened','compaction','relay','checklist','hook_ran','artifact','workspace_snapshot'))""")
        if held == "1.6.4":
            connection.execute("""ALTER TABLE mission_control.stage_request
                ADD COLUMN request_kind text NOT NULL DEFAULT 'question'
                  CHECK(request_kind IN ('question','terminal_hold'))""")
        has_requests = connection.execute(
            "SELECT to_regclass('mission_control.stage_request')"
        ).fetchone()
        if has_requests and has_requests[0]:
            connection.execute("""ALTER TABLE mission_control.stage_request
                DROP CONSTRAINT IF EXISTS stage_request_request_kind_check,
                ADD CHECK(request_kind IN ('question','terminal_hold','budget'))""")
        if held == "1.6.0":
            connection.execute("""ALTER TABLE mission_control.output_candidate
                ADD COLUMN claim_id uuid, ADD COLUMN retry_at timestamptz NOT NULL DEFAULT now()""")
        if held in {"1.0.0", "1.1.0", "1.1.1"}:
            connection.execute("""ALTER TABLE mission_control.principal
                ADD COLUMN catalog_items text[], ADD COLUMN operations text[],
                ADD CHECK ((catalog_items IS NULL) = (operations IS NULL)),
                ADD CHECK (operations IS NULL OR kind IN ('agent','person'))""")
        # 2.1.0: a profile agent may hold operations with no catalog-item limit. The table's
        # CREATE is not rerun on an upgrade, so its check is restated here.
        for (name,) in connection.execute(
            "SELECT conname FROM pg_constraint WHERE conrelid='mission_control.principal'::regclass"
            " AND pg_get_constraintdef(oid)="
            "'CHECK (((catalog_items IS NULL) = (operations IS NULL)))'"
        ).fetchall():
            connection.execute(
                sql.SQL("ALTER TABLE mission_control.principal DROP CONSTRAINT {}").format(
                    sql.Identifier(name)
                )
            )
        connection.execute("""ALTER TABLE mission_control.principal DROP CONSTRAINT IF EXISTS
            principal_items_need_operations, ADD CONSTRAINT principal_items_need_operations
            CHECK (catalog_items IS NULL OR operations IS NOT NULL)""")
        if held == "1.0.0":
            connection.execute("""ALTER TABLE mission_control.audit_row
                DROP CONSTRAINT audit_row_outcome_check,
                ADD CHECK (outcome IN ('sealed','approved','declined','revoked','started',
                  'principal_revoked','item_put','item_retired','item_revoked','definitions_approved'))""")
        has_commands = connection.execute(
            "SELECT to_regclass('mission_control.addressed_command')"
        ).fetchone()
        if has_commands and has_commands[0]:
            connection.execute("""ALTER TABLE mission_control.addressed_command
                DROP CONSTRAINT addressed_command_disposition_check,
                ADD CHECK(disposition IN('accepted','applied','stopped','stale','revoked',
                  'unsupported_target')),
                DROP CONSTRAINT addressed_command_kind_check,
                ADD CHECK(kind IN('tell','add_context','interrupt','relay','pause','resume','stop',
                  'raise_budget'))""")
            # 2.1.0: the operation a command was accepted under; filled per tenant below, before
            # the column is made NOT NULL. Read by functions the replay makes, so added first.
            connection.execute("""ALTER TABLE mission_control.addressed_command
                ADD COLUMN IF NOT EXISTS operation text
                  CHECK (operation ~ '^[a-z][a-z0-9_]{0,39}$')""")
        # 2.0.0 (FV-D265): the derived search index replaces the projection and
        # navigate_catalog. Both were derived from catalog items, so nothing is lost; the new
        # index fills itself the first time a read finds an item without rows.
        connection.execute("SET LOCAL ROLE mc_owner")
        connection.execute(
            "DROP FUNCTION IF EXISTS mission_control.navigate_catalog(uuid, uuid, jsonb)"
        )
        connection.execute(
            "DROP FUNCTION IF EXISTS mission_control.index_catalog_projection"
            "(uuid, uuid, text, text, text, jsonb)"
        )
        connection.execute("DROP TABLE IF EXISTS mission_control.catalog_projection")
        old_find = held in {"1.0.0", "1.1.0", "1.1.1"}
        if old_find:
            connection.execute("SET LOCAL ROLE mc_installation")
            connection.execute("DROP FUNCTION mission_control.find_principal(text,text)")
        existing_changes = _upgrade_record_change(connection)
        target = _statements(versions, TARGET)
        dropped = drop_changed_overloads(connection, target)
        for role, statement in target:
            # Reapply the ACL after CREATE and repair installs upgraded by the first release.
            recreate = regrants(statement, dropped | {"find_principal"})
            if (role, statement) in previous and not recreate:
                continue
            if existing_changes and statement.startswith(
                "CREATE TABLE mission_control.record_change ("
            ):
                continue
            if (
                has_commands
                and has_commands[0]
                and statement.startswith("CREATE TABLE mission_control.addressed_command (")
            ):
                continue
            if (
                has_requests
                and has_requests[0]
                and statement.startswith("CREATE TABLE mission_control.stage_request (")
            ):
                continue
            if held == "1.6.0" and statement.startswith(
                "CREATE TABLE mission_control.output_candidate ("
            ):
                continue
            if statement.startswith(
                (
                    "CREATE TABLE mission_control.audit_row (",
                    "CREATE TABLE mission_control.entry (",
                    "CREATE TABLE mission_control.principal (",
                    "CREATE TABLE mission_control.unit (",
                )
            ):
                continue
            if (
                statement.startswith("CREATE TABLE mission_control.catalog_item (")
                and catalog
                and catalog[0]
            ):
                continue
            connection.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(role)))
            if statement.startswith("CREATE POLICY "):
                # A policy whose roles changed (1.6.55 adds mc_exit) is made again.
                head = statement.split()
                connection.execute(
                    sql.SQL("DROP POLICY IF EXISTS {} ON {}").format(
                        sql.Identifier(head[2]), sql.SQL(head[4])
                    )
                )
            if statement.startswith("CREATE FUNCTION"):
                statement = statement.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1)
            connection.execute(statement)
        connection.execute("SET LOCAL ROLE mc_owner")
        for (tenant,) in tenants:
            connection.execute("SELECT set_config('mc.tenant_id', %s, true)", (str(tenant),))
            rename_operations(connection, tenant)
        connection.execute(
            "ALTER TABLE mission_control.addressed_command ALTER COLUMN operation SET NOT NULL"
        )
        connection.execute("REVOKE CREATE ON SCHEMA mission_control FROM mc_installation")
        connection.execute("RESET ROLE")
        if read_held_version(connection) != TARGET:
            raise ContractError("upgrade did not establish the requested version")
    return "upgraded"
