"""Exercise supported upgrades with existing run history and a stale, reproducible search index."""

from pathlib import Path
from uuid import uuid4

from mission_control_db_contract.check import run_check
from mission_control_db_contract.disposable import disposable_database
from mission_control_db_contract.errors import ContractError
from mission_control_db_contract.install import install
from mission_control_db_contract.sources import read_sources
from mission_control_db_contract.upgrade import EARLIER, TARGET, upgrade


def prove_upgrade(root: Path) -> None:
    sources = read_sources(root)
    for version in sorted(EARLIER):
        with disposable_database(root) as db:
            install(db, {}, version)
            tenant, run = uuid4(), uuid4()
            db.execute(
                "INSERT INTO mission_control.tenant (id,application,slug)"
                " VALUES (%s,'fixture','old')",
                (tenant,),
            )
            db.execute(
                """INSERT INTO mission_control.run
                (tenant_id,id,workflow_id,configuration_hash,root_run_id,status,created_at)
                VALUES (%s,%s,%s,%s,%s,'pending',now())""",
                (tenant, run, uuid4(), "sha256:" + "a" * 64, run),
            )
            if version == "1.1.4":
                db.execute(
                    """INSERT INTO mission_control.catalog_item
                    (tenant_id,kind,item,version,version_key,ref,hash,document,state,admitted,runnable)
                    SELECT %s,'schema','old','1','1','schema:old@1',
                    'sha256:' || encode(sha256(convert_to(doc,'UTF8')),'hex'),doc,'active',true,true
                    FROM (VALUES ('{"body":{},"ref":"schema:old@1"}')) t(doc)""",
                    (tenant,),
                )
                db.execute("""INSERT INTO mission_control.catalog_projection
                    (tenant_id,ref,hash,entries) SELECT tenant_id,ref,hash,'[{"old":true}]'::jsonb
                    FROM mission_control.catalog_item""")
                # The first 1.0.0 -> 1.1.4 upgrade recreated this function with default grants.
                db.execute("GRANT EXECUTE ON FUNCTION mission_control.find_principal TO PUBLIC")
                db.execute("REVOKE EXECUTE ON FUNCTION mission_control.find_principal FROM mc_api")
            if (upgrade(db), upgrade(db)) != ("upgraded", "unchanged"):
                raise ContractError(f"upgrade from {version} did not settle")
            if db.execute("SELECT id FROM mission_control.run").fetchall() != [(run,)]:
                raise ContractError(f"upgrade from {version} lost run history")
            # 2.0.0 (FV-D265): the projection and navigate_catalog are gone; the index is new.
            if db.execute(
                "SELECT to_regclass('mission_control.catalog_projection'),"
                " to_regprocedure('mission_control.navigate_catalog(uuid,uuid,jsonb)'),"
                " to_regclass('mission_control.catalog_search_doc') IS NOT NULL"
            ).fetchone() != (None, None, True):
                raise ContractError(f"upgrade from {version} retained obsolete discovery objects")
            if version == "1.1.4" and db.execute(
                "SELECT ref FROM mission_control.catalog_item"
            ).fetchall() != [("schema:old@1",)]:
                raise ContractError(f"upgrade from {version} lost catalog rows")
            if issues := run_check(db, sources):
                raise ContractError("\n".join(issues))
            if db.execute(
                "SELECT 1 FROM pg_constraint WHERE conrelid='mission_control.unit'::regclass"
                " AND pg_get_constraintdef(oid)='CHECK ((stage = address))'"
            ).fetchone():
                raise ContractError(f"upgrade from {version} retained the static address guard")
            print(
                f"{version} -> {TARGET}: existing history, grants, current schema and retry passed",
                flush=True,
            )
