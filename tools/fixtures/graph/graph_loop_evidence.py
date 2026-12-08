"""Verify the actual disposable loop plan, receipts, reviewed revision IDs and selected content."""

import argparse
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

import psycopg
from tools.fixtures.graph.graph_session import save
from tools.fixtures.graph.provision_catalog_fixture import ROOT, require

from mission_control_db_contract.disposable import (
    find_admin_url,
    find_superuser_url,
    replace_database,
)


def inspect(folder: Path):
    run = UUID(folder.name)
    marker = (ROOT / "deployments/local/.generated/disposable-project").read_text().strip()
    require(marker == "3d0c8fe2-953b-4a7f-be21-96f956aec77a", "Unknown disposable installation")
    uri = replace_database(
        find_superuser_url(ROOT), urlsplit(find_admin_url(ROOT)).path.lstrip("/")
    )
    with psycopg.connect(uri, options="-c default_transaction_read_only=on") as conn:
        rows = conn.execute(
            "SELECT address,attempt,plan_hash,plan FROM mission_control.unit_attempt "
            "WHERE run_id=%s ORDER BY address,attempt",
            (run,),
        ).fetchall()
        evidence = conn.execute(
            "SELECT unit_address,attempt,session,kind,facts,body_hash FROM mission_control.entry "
            "WHERE run_id=%s AND kind IN "
            "('workspace_snapshot','plan_delivered','model_call','session_ended') "
            "ORDER BY position",
            (run,),
        ).fetchall()
        summary = conn.execute(
            "SELECT expansion FROM mission_control.unit WHERE run_id=%s AND address='reports'",
            (run,),
        ).fetchone()
    plans = {
        address: {"attempt": attempt, "hash": digest, "plan": plan}
        for address, attempt, digest, plan in rows
    }
    save(folder / "sealed-body-plans.json", plans)
    save(
        folder / "provider-facts.json",
        [
            dict(
                zip(("address", "attempt", "session", "kind", "facts", "body_hash"), r, strict=True)
            )
            for r in evidence
        ],
    )
    if not summary or not summary[0]:
        return
    summary = summary[0]
    save(folder / "loop-selection.json", summary)
    if "2/write" not in "".join(plans):
        return
    first = plans["reports/iter:1/write"]["plan"]
    second = plans["reports/iter:2/write"]["plan"]
    prior = second.get("loop_round")
    if prior:
        mode = prior["mode"]
        require(
            (first["loop_round"]["logical_session"] == prior["logical_session"])
            == (mode == "continue"),
            "Logical session ID did not match mode",
        )
        require(
            bool(prior["origins"]) == (mode == "continue"), "Authorized history does not match mode"
        )
        require(
            prior["previous"]["facts"]["verify.accepted"] is False,
            "Round 2 has wrong prior verdict",
        )
        first_verdict = prior["previous"]["feedback"]
        require(
            first_verdict and len(first_verdict[0]["assessment"]["findings"]) == 10,
            "Full prior judge findings missing",
        )
        judge = plans["reports/iter:2/verify"]["plan"]["loop_round"]
        require(
            judge["mode"] == "fresh" and not judge["origins"] and not judge["previous"],
            "Judge can see prior producer context",
        )
        if mode == "continue":
            require(
                second["workspace_source"] == prior["origins"][-1], "Restored a different snapshot"
            )
    if folder.parent.name == "loop-optimizer-best-tie":
        require(
            summary["winner"] == 2 and [r["score"] for r in summary["history"]] == [40, 70, 40, 70],
            "Incorrect tie selection",
        )
    print(folder.parent.name, run, summary.get("reason"), summary.get("winner"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", nargs="+", type=Path)
    for folder in parser.parse_args().folder:
        inspect(folder)
