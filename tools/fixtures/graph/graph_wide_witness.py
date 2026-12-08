"""Reconcile a real wide map using one consistent ledger snapshot and immutable API reads."""

import argparse
import json
import time
from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from tools.dev.runs import Client
from tools.fixtures.graph.graph_map_fixture import reopen
from tools.fixtures.graph.graph_session import ROOT, save

from mission_control.adapters.local.missionctl_profile import read_profile_file
from mission_control_db_contract.disposable import find_admin_url


def snapshot(run, crash):
    with psycopg.connect(find_admin_url(ROOT), row_factory=dict_row) as db:
        db.execute("BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        db.execute("SET LOCAL ROLE mc_installation")
        tenant = db.execute(
            "SELECT id FROM mission_control.tenant WHERE application=%s", ("ai-engineer",)
        ).fetchone()["id"]
        db.execute("SET LOCAL ROLE mc_owner")
        db.execute("SELECT set_config('mc.tenant_id',%s,true)", (str(tenant),))
        overview = db.execute(
            "SELECT position,status,result,accepted FROM mission_control.run WHERE id=%s", (run,)
        ).fetchone()
        scopes = db.execute(
            """SELECT u.scope,count(*) AS members,
                   count(*) filter(where u.status='accepted') AS accepted,
                   count(*) filter(where u.status in ('rejected','failed')) AS failed,
                   min(u.address) AS first,max(u.address) AS last
               FROM mission_control.unit u WHERE u.run_id=%s AND u.parent='fan'
               GROUP BY u.scope ORDER BY u.scope""",
            (run,),
        ).fetchall()
        peak = db.execute(
            """WITH bounds AS (
              SELECT a.admitted_at AS t,1 AS delta FROM mission_control.unit_attempt a
                JOIN mission_control.unit u USING(run_id,address)
                WHERE a.run_id=%s AND u.kind='agent'
              UNION ALL SELECT a.settled_at,-1 FROM mission_control.unit_attempt a
                JOIN mission_control.unit u USING(run_id,address) WHERE a.run_id=%s
                AND u.kind='agent' AND a.settled_at IS NOT NULL),
            counted AS (SELECT sum(sum(delta)) OVER(ORDER BY t) AS seats FROM bounds GROUP BY t)
            SELECT max(seats)::integer AS peak FROM counted""",
            (run, run),
        ).fetchone()["peak"]
        after = []
        if crash:
            for start in crash["starts"]:
                address = start["unit"]["address"]
                after += db.execute(
                    """SELECT a.address,a.attempt,a.plan_hash,a.configuration_hash,
                    a.admitted_at,a.start_requested_at,a.session_started_at,a.settled_at,a.settlement,
                    jsonb_array_length(a.sessions) AS sessions,u.status,
                    (SELECT count(*) FROM mission_control.output_revision v WHERE v.run_id=a.run_id
                     AND v.address=a.address AND v.attempt=a.attempt
                     AND v.output='out') AS revisions
                    FROM mission_control.unit_attempt a
                    JOIN mission_control.unit u USING(run_id,address)
                    WHERE a.run_id=%s AND a.address=%s ORDER BY a.attempt""",
                    (run, address),
                ).fetchall()
        return json.loads(
            json.dumps(
                {"run": overview, "historical_peak": peak, "scopes": scopes, "recovered": after},
                default=str,
            )
        )


def monitor(args):
    dest = args.out / "map-wide" / args.run
    profile = ROOT / "deployments/local/.generated/profile/.missionctl/belllabs-local.json"
    while True:
        marker = dest / "worker-crash.json"
        crash = json.loads(marker.read_bytes()) if marker.exists() else None
        result = snapshot(args.run, crash)
        save(dest / "wide-observation.json", result)
        assert result["historical_peak"] <= 3
        if result["scopes"]:
            assert sorted(s["members"] for s in result["scopes"]) == [46] + [200] * 10
        after = result["recovered"]
        if (
            crash
            and after
            and all(s["status"] == "accepted" for s in after)
            and not (dest / "recovery-proof.json").exists()
        ):
            from datetime import datetime

            stamped = datetime.fromisoformat(crash["committed_at"])
            starts = {s["unit"]["address"]: s for s in crash["starts"]}
            assert len(after) == len(starts)
            reader = Client(read_profile_file(profile))
            try:
                for outcome in after:
                    admitted = starts[outcome["address"]]
                    assert outcome["attempt"] == outcome["sessions"] == outcome["revisions"] == 1
                    assert outcome["plan_hash"] == admitted["plan_hash"]
                    assert (
                        datetime.fromisoformat(outcome["admitted_at"])
                        <= stamped
                        <= datetime.fromisoformat(outcome["session_started_at"])
                    )
                    outcome["output"] = reopen(reader, args.run, outcome["address"], "out")
            finally:
                reader.http.close()
            save(
                dest / "recovery-proof.json",
                {
                    "original_tick": crash["tick_id"],
                    "scope": crash["scope"],
                    "recovered": after,
                    "peak": result["historical_peak"],
                },
            )
        if result["run"]["status"] == "ended":
            save(dest / "run.json", result["run"])
            assert result["run"]["accepted"]
            reader = Client(read_profile_file(profile))
            try:
                head, rows = reopen(reader, args.run, "fan", "results")
            finally:
                reader.http.close()
            assert [r["key"] for r in rows] == [f"k{i:04d}" for i in range(1, 2047)]
            assert all(r["status"] == "accepted" for r in rows)
            save(dest / "independent-results.json", {"revision": head, "members": rows})
            return
        if not args.watch:
            return
        time.sleep(30)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run", required=True)
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--watch", action="store_true")
    monitor(p.parse_args())
