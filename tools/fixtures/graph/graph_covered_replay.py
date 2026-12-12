"""Replay the worker's exact committed covered start and compare its durable allocation."""

import argparse
import json
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID, uuid5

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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--run-id", type=UUID, required=True)
    args = parser.parse_args()
    local = ROOT / "deployments/local/.generated"
    require(
        (local / "disposable-project").read_text().strip()
        == "3d0c8fe2-953b-4a7f-be21-96f956aec77a",
        "Run this against the Session 2 disposable project",
    )
    query = """
        SELECT s.tenant_id,s.address,s.attempt,s.workflow_ref,s.workflow_hash,s.callee_run_id,
          s.inputs,s.allocated_slots,s.released_at,s.cancel_requested, p.root_run_id,p.sponsor_id,
          p.configuration_hash AS parent_configuration,p.position AS parent_position,
          r.position AS child_position,r.sponsor_id AS child_sponsor,r.root_run_id AS child_root,
          r.result AS child_result,d.parent_run_id,d.kind,d.approval_id,d.id AS child_decision,
          pd.approval_id AS parent_approval,s.parent_decision_id, a.plan_hash,a.configuration_hash,
          c.document_hash,c.plan_hash AS rendered_plan,c.per_run_hash,c.hash AS callee_config,
          (SELECT count(*) FROM mission_control.run WHERE parent_run_id=p.id) AS children,
          (SELECT count(*) FROM mission_control.launch_decision
             WHERE run_id=r.id) AS child_decisions
        FROM mission_control.stage_call s
        JOIN mission_control.unit_attempt a USING (run_id,address,attempt)
        JOIN mission_control.run p ON p.id=s.run_id
        JOIN mission_control.run r ON r.id=s.callee_run_id
        JOIN mission_control.effective_run_configuration c ON c.run_id=r.id
        JOIN mission_control.launch_decision d ON d.run_id=r.id
        JOIN mission_control.launch_decision pd ON pd.id=s.parent_decision_id
        WHERE s.run_id=%s AND s.address='delegated' AND s.attempt=1
    """
    url = read_env_file(local / "local.env")["MC_DATABASE_URL_UNIT"]
    admin = replace_database(build_superuser_url(ROOT), urlsplit(url).path.lstrip("/"))

    def observe():
        with psycopg.connect(admin, row_factory=dict_row) as db:
            db.execute("SET TRANSACTION READ ONLY")
            return db.execute(query, (args.run_id,)).fetchone()

    first = observe()
    require(
        first and first["kind"] == "covered" and first["parent_run_id"] == args.run_id,
        "Dedicated covered decision missing",
    )
    require(
        first["children"] == first["child_decisions"] == 1
        and first["allocated_slots"] == 1
        and first["child_sponsor"] == first["sponsor_id"]
        and first["child_root"] == first["root_run_id"]
        and first["approval_id"] == first["parent_approval"]
        and first["released_at"],
        "Allocation differs",
    )
    parent = args.run_id
    child = first["callee_run_id"]
    params = (
        parent,
        first["address"],
        first["attempt"],
        first["plan_hash"],
        first["configuration_hash"],
        child,
        uuid5(child, "launch-decision"),
        "launch_start",  # the launch start's name, the engine's covered start's audit operation
        uuid5(child, "launch-audit"),
        first["document_hash"],
        first["rendered_plan"],
        first["per_run_hash"],
        first["callee_config"],
        Jsonb(first["inputs"]),
    )
    with psycopg.connect(url) as worker:
        worker.execute("SELECT set_config('mc.tenant_id',%s,true)", (str(first["tenant_id"]),))
        start_call = (
            "SELECT mission_control.start_covered_call(" + ",".join(["%s"] * len(params)) + ")"
        )
        returned = worker.execute(start_call, params).fetchone()[0]
        try:
            with worker.transaction():
                worker.execute(start_call, (*params[:-1], Jsonb([])))
        except psycopg.Error as error:
            refusal = {"state": error.sqlstate, "reason": error.diag.message_primary}
        else:
            raise AssertionError("A conflicting replay returned the child")
        require(
            refusal == {"state": "MC599", "reason": "covered_replay_mismatch"},
            "Unexpected conflicting replay disposition",
        )
        projection = worker.execute(
            "SELECT mission_control.read_covered_result(%s,%s,%s)", (parent, first["address"], 1)
        ).fetchone()[0]
        repeated = worker.execute(
            "SELECT mission_control.read_covered_result(%s,%s,%s)", (parent, first["address"], 1)
        ).fetchone()[0]
    require(
        returned == child and repeated == projection and observe() == first,
        "Replay changed committed work",
    )
    dest = args.out / "covered-call"
    if first["cancel_requested"]:
        dest = dest / "cancellation"
    else:
        public = json.loads((dest / str(parent) / "independent-reader.json").read_bytes())[
            "projections"
        ]
        require(
            first["inputs"][0]["selected"]["revision_id"]
            == public["seed"]["revision"]["revision_id"]
            and projection["exports"]["answer"]["revision_id"]
            == public["echo"]["revision"]["revision_id"],
            "Source/export revision differs from independent public reads",
        )
    save(
        dest / str(parent) / "allocation-replay.json",
        json.loads(
            json.dumps(
                {
                    "before": first,
                    "after_equal": True,
                    "repeated_start": returned,
                    "conflicting_start": refusal,
                    "terminal": projection,
                    "terminal_replay_equal": True,
                    "reader": "read-only admin observation and mc_unit wrapper replay",
                },
                default=str,
            )
        ),
    )


if __name__ == "__main__":
    main()
