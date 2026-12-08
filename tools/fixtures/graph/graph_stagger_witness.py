"""Read the original timestamped admission decisions for one Session 2 map."""

import json

import psycopg
from psycopg.rows import dict_row
from tools.fixtures.graph.graph_session import ROOT

from mission_control_db_contract.disposable import find_admin_url


def read_stagger(run_id):
    with psycopg.connect(find_admin_url(ROOT), row_factory=dict_row) as db:
        db.execute("BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        db.execute("SET LOCAL ROLE mc_installation")
        tenant = db.execute(
            "SELECT id FROM mission_control.tenant WHERE application=%s", ("ai-engineer",)
        ).fetchone()["id"]
        db.execute("SET LOCAL ROLE mc_owner")
        db.execute("SELECT set_config('mc.tenant_id',%s,true)", (str(tenant),))
        stamp = db.execute(
            """SELECT expansion->'stagger' AS stamp FROM mission_control.unit
            WHERE run_id=%s AND address='fan'""",
            (run_id,),
        ).fetchone()["stamp"]
        decisions = db.execute(
            """SELECT j.position,j.at,j.scope,d AS decision
          FROM mission_control.run_journal j CROSS JOIN LATERAL
          jsonb_array_elements(j.body->'decisions') d
          WHERE j.run_id=%s AND d->'witness'->>'cause' IN ('stagger_wait','stagger_release')
          ORDER BY j.position,d->>'address'""",
            (run_id,),
        ).fetchall()
        attempts = db.execute(
            """SELECT address,admitted_at,first_model_call_at,settled_at
          FROM mission_control.unit_attempt WHERE run_id=%s AND address LIKE 'fan/item:%%'
          ORDER BY address""",
            (run_id,),
        ).fetchall()
        return json.loads(
            json.dumps({"stamp": stamp, "decisions": decisions, "attempts": attempts}, default=str)
        )
