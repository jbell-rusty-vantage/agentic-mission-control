"""Reopen the RS-1 destinations independently, and audit the public fork points of a run.

`deliveries` reads each arm's frozen export selections, then each destination's own receipt: the
application receiver's database and a Knowledge Services read under a separate reader origin.
It asserts 2 intents per changed arm and 0 for an unchanged one, and writes `verified.json`.
`audit` pages a run's public entries and lists the provider points between signed review and
terminal publication (`fork-point-audit.json`).

From the repository root with PYTHONPATH set to it:
  python tools/fixtures/graph/rs1_verify.py deliveries --campaign DIR --ks-root KS_CHECKOUT \
      --ks-port KS_PORT --ks-runtime KS_RUNTIME
  python tools/fixtures/graph/rs1_verify.py audit ARM_FOLDER
"""

import argparse
import asyncio
import json
import os
import subprocess
from pathlib import Path
from uuid import UUID

from tools.dev.planes import read_env_file
from tools.fixtures.graph.graph_session import save
from tools.fixtures.graph.rs1_application import read_calls, read_products
from tools.fixtures.graph.rs1_delivery import tenant
from tools.fixtures.graph.rs1_people import GENERATED, SignedPage
from tools.record.paid_transcript import pages

from mission_control.adapters.postgres.scope import AsyncpgLoginPool, Scope
from mission_control.adapters.postgres.wrappers.functions import read_export_deliveries
from mission_control.domain.surface.edge_types import TenantId

TARGETS = {"application/sdk-evidence-report", "knowledge"}
FORBIDDEN = {
    "A": "sha256:edd8a6abdcf5e7592b09ff974258b75393c433d989643c16b0c38771dbba2859",
    "U": "sha256:b741a7cd1b73098cc8d4ae34d707ecb53b2d1d1d8c0117779c3a9e596d26311a",
}
CLAIMS = [
    {"claim": "X", "evidence_ids": ["E3"], "position": "disputes", "support": 1},
    {"claim": "X", "evidence_ids": ["E1", "E2"], "position": "supports", "support": 2},
]


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def read_knowledge(args, folder, receipt):
    save(folder / "ks-receipt.json", receipt)
    env = dict(os.environ, KS_PROOF_PORT=str(args.ks_port), KS_PROOF_RUNTIME=str(args.ks_runtime))
    driver = "apps/verification-executor/tests/output-candidate.mjs"
    output = subprocess.check_output(
        ["node", driver, "read-capture", str(folder / "ks-receipt.json")], cwd=args.ks_root, env=env
    )
    captures = json.loads(output)
    save(folder / "ks-independent.json", captures)
    return captures


def read_application(campaign, folder, key, first):
    database = campaign / "product.sqlite"
    (body,) = [row[3] for row in read_products(database) if row[0] == key]
    calls = read_calls(database, key)
    check(sum(method == "POST" for method, _ in calls) == 1, "Expected exactly one POST")
    if first:
        check(("GET", "confirmed") in calls, "Lost acknowledgement was not recovered by probe")
    save(folder / "app-independent.json", {"key": key, "calls": calls, "body": body.decode()})
    return body.decode()


async def deliveries(args):
    url = read_env_file(GENERATED / "local.env")["MC_DATABASE_URL_API"]
    scope = Scope(TenantId(tenant()), "ai-engineer")
    pool = AsyncpgLoginPool("mc_api", url)
    products = []
    delivered = 0
    try:
        for folder in sorted(args.campaign.iterdir()):
            if not (folder / "independent.json").exists():
                continue
            source = json.loads((folder / "independent.json").read_bytes())
            run, rev = source["run"]["run_id"], source["revision"]
            rows = await read_export_deliveries(pool, scope, UUID(run))
            save(folder / "selections.json", rows)
            check({r["target"] for r in rows} == TARGETS and len(rows) == 2, rows)
            decision = json.loads((folder / "decision.json").read_bytes())["reply"]["receipt"]
            check(
                all(
                    r["revision_id"] == rev["revision_id"]
                    and r["hash"] == rev["hash"]
                    and r["guards"][0]["act"] == decision["act"]
                    for r in rows
                ),
                "Selection differs from the signed revision",
            )
            changed = not folder.name.endswith("unchanged-C")
            check(all(r["changed"] == changed for r in rows), "Changed flag differs")
            if changed:
                states = [(r["target"], r["state"], r["receipt"]) for r in rows]
                check(all(r["state"] == "delivered" for r in rows), states)
                ks = next(r for r in rows if r["target"] == "knowledge")["receipt"]
                report, claims = read_knowledge(args, folder, ks)
                check(report["body"] == source["text"] and report["digest"] == rev["hash"], report)
                check(json.loads(claims["body"]) == CLAIMS, claims)
                app = next(r for r in rows if r["target"] != "knowledge")
                body = read_application(args.campaign, folder, app["key"], delivered == 0)
                check(body == report["body"], "Application and KS hold different bytes")
                delivered += 1
                check(report["digest"] not in FORBIDDEN.values(), "A or U reached KS")
            else:
                check(all(r["state"] == "unchanged" and r["key"] is None for r in rows), rows)
            if (folder / "fork.json").exists():
                await fork_line(pool, scope, folder, run)
            planner = json.loads((folder / "planner-input.json").read_bytes())
            if products:
                prior = products[-1]["bytes"].rstrip()
                check(planner["file"] and any(prior in x for x in planner["read"]), planner)
            else:
                check(planner["file"] is None, "First arm opened a prior report")
            products.append(
                {
                    "run": run,
                    "evidence": folder.name,
                    "revision": rev["revision_id"],
                    "hash": rev["hash"],
                    "bytes": source["text"],
                    "sealed": source["run"]["created_at"],
                    "ended": source["run"]["ended_at"],
                    "intents": sum(r["key"] is not None for r in rows),
                }
            )
            (folder / "signed-report.md").write_bytes(source["text"].encode())
        check(products, "No reviewed arm in the campaign")
        stored = read_products(args.campaign / "product.sqlite")
        check(all(row[1]["hash"] not in FORBIDDEN.values() for row in stored), "A or U delivered")
        save(args.campaign / "verified.json", products)
        print([(r["evidence"], r["intents"]) for r in products])
    finally:
        await pool.close()


async def fork_line(pool, scope, folder, child):
    """The chosen child delivered; its parent, the fork source edited to U, froze nothing."""
    state = json.loads((folder / "fork.json").read_bytes())
    check(state["child"] == child and state["stage"] == "delivered", "Fork arm not delivered")
    parent = await read_export_deliveries(pool, scope, UUID(state["parent"]))
    save(folder / "parent-selections.json", parent)
    check(parent == [], "The fork source froze a selection")


def audit(folder):
    receipt = json.loads((folder / "decision.json").read_bytes())["reply"]["receipt"]
    check(receipt["state"] == "effective" and receipt["action"] == "accept", "No accepted review")
    run = json.loads((folder / "submit.json").read_bytes())["run_id"]
    person = SignedPage("Ada")
    try:
        status = person.read("show_run", {"run_id": run})
        entries = list(pages(person.read, run, "list_entries", "entries", limit=100, budget=32000))
    finally:
        person.http.close()
    save(folder / "public-status.json", status)
    (terminal,) = {row["terminal_position"] for row in status["publications"]}
    start = receipt["position"]
    points = [row for row in entries if row["kind"] == "point"]
    result = {
        "run_id": run,
        "signed_review_position": start,
        "terminal_position": terminal,
        "entries": len(entries),
        "points": len(points),
        "last_point_position": max((row["position"] for row in points), default=None),
        "points_between_review_and_close": [
            row["address"] for row in points if start <= row["position"] < terminal
        ],
    }
    save(folder / "fork-point-audit.json", result)
    print(json.dumps(result, indent=2))


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="action", required=True)
    read = sub.add_parser("deliveries", help="independently reopen both destinations per arm")
    read.add_argument("--campaign", type=Path, required=True)
    read.add_argument("--ks-root", type=Path, required=True, help="the KS checkout serving KS")
    read.add_argument("--ks-port", type=int, required=True)
    read.add_argument("--ks-runtime", type=Path, required=True)
    points = sub.add_parser("audit", help="list provider points between review and close")
    points.add_argument("folder", type=Path)
    args = parser.parse_args()
    if args.action == "audit":
        audit(args.folder)
    else:
        asyncio.run(deliveries(args))


if __name__ == "__main__":
    main()
