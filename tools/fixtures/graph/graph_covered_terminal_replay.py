"""Repeat the covered attempt's persisted terminal delivery and verify a single return."""

import argparse
import json
from pathlib import Path
from urllib.parse import urlsplit

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from tools.fixtures.graph.graph_session import ROOT, save
from tools.fixtures.graph.provision_catalog_fixture import require

from mission_control_db_contract.disposable import (
    build_superuser_url,
    read_env_file,
    replace_database,
)


def inspect(parent):
    local = ROOT / "deployments/local/.generated"
    require(
        (local / "disposable-project").read_text().strip()
        == "3d0c8fe2-953b-4a7f-be21-96f956aec77a",
        "Expected Session 2 disposable installation",
    )
    url = read_env_file(local / "local.env")["MC_DATABASE_URL_UNIT"]
    admin = replace_database(build_superuser_url(ROOT), urlsplit(url).path.lstrip("/"))

    def snapshot():
        with psycopg.connect(
            admin, row_factory=dict_row, options="-c default_transaction_read_only=on"
        ) as db:
            return db.execute(
                """
                SELECT s.tenant_id,s.callee_run_id,s.attempt,s.released_at,s.allocated_slots,
                  s.cancel_requested, a.settlement,a.settled_at,a.saved_result,a.result_hash,
                  p.position AS parent_position,r.position AS child_position,
                  (SELECT count(*) FROM mission_control.unit_attempt z
                    WHERE z.run_id=p.id AND z.address=s.address) AS caller_attempts,
                  (SELECT count(*) FROM mission_control.stage_call z
                    WHERE z.run_id=p.id AND z.address=s.address) AS reservations
                FROM mission_control.stage_call s JOIN mission_control.unit_attempt a
                  USING(run_id,address,attempt)
                JOIN mission_control.run p ON p.id=s.run_id
                JOIN mission_control.run r ON r.id=s.callee_run_id
                WHERE p.id=%s AND s.address='delegated' AND s.attempt=1
            """,
                (parent,),
            ).fetchone()

    first = snapshot()
    require(first and first["settled_at"] and first["released_at"], "No settled reservation")
    require(first["caller_attempts"] == first["reservations"] == 1, "Unexpected duplicate")
    replies = []
    with psycopg.connect(url) as worker:
        worker.execute("SELECT set_config('mc.tenant_id',%s,true)", (str(first["tenant_id"]),))
        for _ in range(2):
            terminal = worker.execute(
                "SELECT mission_control.read_covered_result(%s,'delegated',1)", (parent,)
            ).fetchone()[0]
            wrote = worker.execute(
                "SELECT mission_control.settle_unit_attempt(%s,'delegated',1,%s,%s,%s)",
                (parent, first["settlement"], Jsonb(first["saved_result"]), first["result_hash"]),
            ).fetchone()[0]
            replies.append({"terminal": terminal, "new_settlement": wrote})
        unknown = worker.execute(
            "SELECT mission_control.read_covered_result(%s,'delegated',2)", (parent,)
        ).fetchone()[0]
    require(
        unknown is None and replies[0] == replies[1] and replies[0]["new_settlement"] is False,
        "Duplicate or wrong attempt claimed the original result",
    )
    require(first == snapshot(), "Replay changed a settlement, reservation or journal position")
    return json.loads(
        json.dumps(
            {
                "run": parent,
                "persisted": first,
                "terminal_deliveries": replies,
                "unknown_attempt": unknown,
                "after_equals_before": True,
            },
            default=str,
        )
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--register", type=Path, required=True)
    parser.add_argument("--extra-run", action="append", default=[])
    args = parser.parse_args()
    rows = json.loads(args.register.read_bytes())
    ids = [row["parent"] for row in rows] + args.extra_run
    save(args.register.parent / "terminal-replay.json", [inspect(ident) for ident in ids])


if __name__ == "__main__":
    main()
