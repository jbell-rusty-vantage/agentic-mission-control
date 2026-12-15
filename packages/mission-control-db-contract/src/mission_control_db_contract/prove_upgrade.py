"""Exercise supported upgrades with existing run history and a stale, reproducible search index.

From 2.0.1 the proof also seeds the rows the operation rename rewrites (a scoped agent that sealed a
run, a scoped person, staged acts, a command, an unadmitted item) and checks what 2.1.0 makes of
them: grants and pending acts in the new names, old audit rows still steering, `admit_catalog_item`,
and a profile agent with no catalog-item limit.
"""

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid4

import psycopg

from mission_control_db_contract.check import run_install_check
from mission_control_db_contract.disposable import disposable_database
from mission_control_db_contract.errors import ContractError
from mission_control_db_contract.install import install
from mission_control_db_contract.sources import read_sources
from mission_control_db_contract.upgrade import EARLIER, RENAMED_IN_2_1_0, TARGET, upgrade

HASH = "sha256:" + "a" * 64
GRAPH = "{}"
AGENT_OPERATIONS = ["accept_command", "check", "compose", "start", "submit"]
PERSON_OPERATIONS = ["list_items", "put_item", "show_item"]
RENAMED = dict(RENAMED_IN_2_1_0)


@dataclass(frozen=True)
class RenameFixture:
    """The rows of a 2.0.1 tenant that the operation rename rewrites, by id."""

    tenant: UUID
    run: UUID
    agent: UUID
    person: UUID
    pending_act: UUID
    expired_act: UUID
    item_ref: str


def seed_rename_fixture(db: psycopg.Connection, tenant: UUID, run: UUID) -> RenameFixture:
    """Rows as 2.0.1's own functions write them, in today's names, as the superuser."""
    agent, person, workflow, approval = uuid4(), uuid4(), uuid4(), uuid4()
    pending_act, expired_act = uuid4(), uuid4()
    graph_hash = "sha256:" + hashlib.sha256(GRAPH.encode()).hexdigest()
    db.execute(
        """INSERT INTO mission_control.principal
           (id,tenant_id,kind,issuer,issuer_subject,written_by,operations,catalog_items)
           VALUES (%s,%s,'agent','fixture','agent','installer',%s,ARRAY['workflow:demo']),
                  (%s,%s,'person','fixture','person','installer',%s,ARRAY['skill:demo'])""",
        (agent, tenant, AGENT_OPERATIONS, person, tenant, PERSON_OPERATIONS),
    )
    db.execute(
        "INSERT INTO mission_control.workflow (id,tenant_id,owner_id) VALUES (%s,%s,%s)",
        (workflow, tenant, person),
    )
    db.execute(
        """INSERT INTO mission_control.effective_run_configuration
           (run_id,tenant_id,workflow_id,version,hash,stable_hash,per_run_hash,document_hash,
            plan_hash,renderer_version,manifest_hash,lock_hash,check_result_id,graph_hash,
            compile_product_hash,scheduler,scope_width,silence_bound_s,reconcile_interval_s,
            admission_batch,fairness,graph,stage_configurations,inputs,blobs,sealed_by)
           VALUES (%(run)s,%(tenant)s,%(workflow)s,'1.0',%(h)s,%(h)s,%(h)s,%(h)s,%(h)s,1,%(h)s,
            %(h)s,%(check)s,%(graph_hash)s,%(h)s,'fixture',1,1,1,1,'by_address',%(graph)s,'{}',
            '[]',ARRAY[%(h)s],%(agent)s)""",
        {"run": run, "tenant": tenant, "workflow": workflow, "h": HASH, "check": uuid4(),
         "graph_hash": graph_hash, "graph": GRAPH, "agent": agent},
    )  # fmt: skip
    db.execute(
        """INSERT INTO mission_control.approval
           (id,tenant_id,kind,state,workflow_id,run_id,configuration_hash,plan_hash,
            renderer_version,short_code,opened_by,lapses_at,required,approvals,request_id)
           VALUES (%s,%s,'one_start','pending',%s,%s,%s,%s,1,'ABCDEF',%s,now()+interval '1 day',
            '{}','[]','seal-1')""",
        (approval, tenant, workflow, run, HASH, HASH, agent),
    )
    authority = {"grant": "scoped", "operations": AGENT_OPERATIONS}
    chain = [{"principal": str(agent), "kind": "agent"}]
    db.execute(
        """INSERT INTO mission_control.audit_row
           (id,tenant_id,operation,request_id,subject_id,actor_chain,authority,outcome,inputs)
           VALUES (%s,%s,'submit','seal-1',%s,%s,%s,'sealed','{}')""",
        (uuid4(), tenant, agent, json.dumps(chain), json.dumps(authority)),
    )
    db.execute(
        """INSERT INTO mission_control.person_page_act
           (tenant_id,id,person,creator,request_id,operation,fields,expires_at)
           VALUES (%s,%s,%s,%s,'act-1','resolve_review','{}',now()+interval '1 hour'),
                  (%s,%s,%s,%s,'act-2','resolve_review','{}',now()-interval '1 hour')""",
        (tenant, pending_act, person, person, tenant, expired_act, person, person),
    )
    db.execute(
        """INSERT INTO mission_control.addressed_command
           (tenant_id,run_id,address,attempt,generation,actor,request_id,kind,payload,digest,
            received,disposition)
           VALUES (%s,%s,'',0,1,%s,'command-1','tell','{}','digest',1,'accepted')""",
        (tenant, run, agent),
    )
    document = '{"body":{},"ref":"skill:demo@1"}'
    db.execute(
        """INSERT INTO mission_control.catalog_item
           (tenant_id,kind,item,version,version_key,ref,hash,document,state,admitted,runnable,
            publisher_id)
           SELECT %s,'skill','demo','1','1','skill:demo@1',
             'sha256:' || encode(sha256(convert_to(%s,'UTF8')),'hex'),%s,'active',false,true,%s""",
        (tenant, document, document, agent),
    )
    return RenameFixture(tenant, run, agent, person, pending_act, expired_act, "skill:demo@1")


def _one(db: psycopg.Connection, query: str, arguments: tuple[object, ...] = ()) -> object:
    row = db.execute(query, arguments).fetchone()
    return None if row is None else row[0]


def _refused(db: psycopg.Connection, query: str, arguments: tuple[object, ...]) -> str:
    """The message a statement is refused with, or "" when it passes."""
    try:
        with db.transaction():
            db.execute(query, arguments)
    except psycopg.Error as error:
        return str(error.diag.message_primary or error)
    return ""


def check_rename_fixture(db: psycopg.Connection, fixture: RenameFixture) -> list[str]:
    """What 2.1.0 must have made of the 2.0.1 rows; one line per failure."""
    failures: list[str] = []
    db.execute("SELECT set_config('mc.tenant_id', %s, false)", (str(fixture.tenant),))
    old_names = sorted(RENAMED)
    if _one(db, "SELECT count(*) FROM mission_control.principal WHERE operations && %s::text[]",
            (old_names,)):  # fmt: skip
        failures.append("a grant still holds an old name")
    expected_person = sorted({RENAMED[name] for name in PERSON_OPERATIONS})
    revision = db.execute(
        "SELECT old_operations, new_operations FROM mission_control.person_grant_revision"
        " WHERE person=%s", (fixture.person,),
    ).fetchall()  # fmt: skip
    if revision != [(PERSON_OPERATIONS, expected_person)]:
        failures.append(f"the person's change is not recorded once: {revision}")
    steer, old_steer = (
        _one(db, "SELECT mission_control.steering_authorized(%s,%s,%s)",
             (fixture.run, fixture.agent, name))
        for name in (RENAMED["accept_command"], "accept_command")
    )  # fmt: skip
    if (steer, old_steer) != (True, False):
        failures.append(f"steering across the rename: {steer}, {old_steer}")
    acts: dict[UUID, str] = dict(db.execute(
        "SELECT id, operation FROM mission_control.person_page_act WHERE id IN (%s,%s)",
        (fixture.pending_act, fixture.expired_act),
    ).fetchall())  # fmt: skip
    if acts != {fixture.pending_act: RENAMED["resolve_review"],
                fixture.expired_act: "resolve_review"}:  # fmt: skip
        failures.append(f"staged acts: {acts}")
    if (
        _one(db, "SELECT operation FROM mission_control.addressed_command")
        != RENAMED["accept_command"]
    ):
        failures.append("the command's operation is not the control command's")
    failures += check_admission(db, fixture)
    failures += check_profile_agent(db, fixture)
    db.execute("RESET mc.tenant_id")
    return failures


def check_admission(db: psycopg.Connection, fixture: RenameFixture) -> list[str]:
    """`admit_catalog_item` admits the agent's item once, with one audit row."""
    chain = json.dumps([{"principal": str(fixture.person), "kind": "person"}])
    authority = json.dumps({"grant": "owner"})
    replies = [
        _one(db, "SELECT mission_control.admit_catalog_item(%s,%s,'catalog_admit',%s,%s,%s,%s,"
                 "'admit-1')",
             (fixture.tenant, fixture.item_ref, uuid4(), fixture.person, chain, authority))
        for _ in range(2)
    ]  # fmt: skip
    changed = [reply["changed"] for reply in replies if isinstance(reply, dict)]
    rows = _one(db, "SELECT count(*) FROM mission_control.audit_row WHERE outcome='item_admitted'")
    admitted = _one(db, "SELECT admitted FROM mission_control.catalog_item WHERE ref=%s",
                    (fixture.item_ref,))  # fmt: skip
    if (changed, rows, admitted) != ([True, False], 1, True):
        return [f"admission: changed {changed}, rows {rows}, admitted {admitted}"]
    return []


def check_profile_agent(db: psycopg.Connection, fixture: RenameFixture) -> list[str]:
    """A scoped agent may hold operations with no catalog-item limit; a person may not."""
    failures = []
    put = "SELECT mission_control.put_scoped_principal(%s,%s,%s,'fixture',%s,%s,%s)"
    profile_agent = uuid4()
    arguments = (profile_agent, fixture.tenant, "agent", "profile", ["catalog_find"], None)
    for attempt in ("first", "repeat"):
        if message := _refused(db, put, arguments):
            failures.append(f"a profile agent's {attempt} put was refused: {message}")
    with_items = (*arguments[:5], ["skill:demo"])
    if "different grants" not in _refused(db, put, with_items):
        failures.append("a profile agent's grant changed to a list of items")
    person = (uuid4(), fixture.tenant, "person", "nobody", ["catalog_show"], None)
    if "Invalid scoped agent grant" not in _refused(db, put, person):
        failures.append("a person was put with no catalog-item limit")
    return failures


def prove_upgrade(root: Path) -> None:
    sources = read_sources(root)
    for version in sorted(EARLIER):
        with disposable_database(root) as db:
            install(db, {}, version)
            if version.startswith(("2.1.", "2.2.")):
                if issues := run_install_check(db, sources, version):
                    raise ContractError(f"fresh install {version}: " + "; ".join(issues))
                with db.transaction(force_rollback=True):
                    db.execute(
                        "REVOKE EXECUTE ON FUNCTION mission_control.contract_version FROM mc_api"
                    )
                    issues = run_install_check(db, sources, version)
                    if not any("contract_version: mc_api lacks" in issue for issue in issues):
                        raise ContractError(f"missing API grant accepted at {version}")
                with db.transaction(force_rollback=True):
                    db.execute("GRANT EXECUTE ON FUNCTION mission_control.read_run_feed TO mc_unit")
                    issues = run_install_check(db, sources, version)
                    if not any("read_run_feed: mc_unit holds" in issue for issue in issues):
                        raise ContractError(f"extra unit grant accepted at {version}")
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
            fixture = seed_rename_fixture(db, tenant, run) if version == "2.0.1" else None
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
            if fixture is not None and (failures := check_rename_fixture(db, fixture)):
                raise ContractError(f"upgrade from {version}: " + "; ".join(failures))
            if db.execute(
                "SELECT proname FROM pg_proc WHERE pronamespace='mission_control'::regnamespace"
                " GROUP BY proname HAVING count(*) > 1"
            ).fetchall():
                raise ContractError(f"upgrade from {version} left a function with two overloads")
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
            if issues := run_install_check(db, sources, TARGET):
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
            if fixture is not None:
                print(
                    f"{version} -> {TARGET}: grants, staged acts, commands and steering renamed",
                    flush=True,
                )
