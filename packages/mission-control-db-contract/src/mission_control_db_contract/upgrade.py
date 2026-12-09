"""Transactional upgrade preserving historical submissions and accepted heads."""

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

TARGET = "2.0.1"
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
}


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
              'host_ceiling_set'))""")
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
        connection.execute("REVOKE CREATE ON SCHEMA mission_control FROM mc_installation")
        connection.execute("RESET ROLE")
        if read_held_version(connection) != TARGET:
            raise ContractError("upgrade did not establish the requested version")
    return "upgraded"
