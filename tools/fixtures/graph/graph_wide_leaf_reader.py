"""Reopen every accepted wide-map leaf through the normal independent reader API."""

import argparse
import hashlib
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import psycopg
from tools.dev.runs import Client
from tools.fixtures.graph.graph_map_fixture import reopen
from tools.fixtures.graph.graph_session import ROOT, save

from mission_control.adapters.local.missionctl_profile import read_profile_file
from mission_control_db_contract.disposable import find_admin_url

EXPECTED = {f"k{n:04d}" for n in range(1, 2047)}
ADDRESS = re.compile(r"fan/item:(k[0-9]{4})/work")


def available(run):
    with psycopg.connect(find_admin_url(ROOT)) as db:
        db.execute("BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        db.execute("SET LOCAL ROLE mc_installation")
        tenant = db.execute(
            "SELECT id FROM mission_control.tenant WHERE application=%s", ("ai-engineer",)
        ).fetchone()[0]
        db.execute("SET LOCAL ROLE mc_owner")
        db.execute("SELECT set_config('mc.tenant_id',%s,true)", (str(tenant),))
        return [
            address
            for (address,) in db.execute(
                """SELECT address FROM mission_control.unit
            WHERE run_id=%s AND parent='fan' AND status='accepted' AND attempt=1
            ORDER BY address COLLATE "C" """,
                (run,),
            ).fetchall()
        ]


def audit(run, folder):
    receipts = folder / "leaf-reads.ndjson"
    done = {}

    def accept(row):
        key = row["key"]
        assert key in EXPECTED and key not in done and row["bytes"] == key
        assert row["hash"] == "sha256:" + hashlib.sha256(key.encode()).hexdigest()
        assert row["revision"] == 1 and row["size"] == 5
        done[key] = row

    if receipts.exists():
        for line in receipts.read_text(encoding="utf-8").splitlines():
            accept(json.loads(line))
    local = threading.local()
    clients = []
    profile = read_profile_file(
        ROOT / "deployments/local/.generated/profile/.missionctl/belllabs-local.json"
    )

    def read(address):
        if not hasattr(local, "client"):
            local.client = Client(profile)
            clients.append(local.client)
        receipt, body = reopen(local.client, run, address, "out")
        assert receipt["availability"] == "present" and receipt["acceptance_position"] is not None
        return {
            "address": address,
            "key": ADDRESS.fullmatch(address)[1],
            "bytes": body,
            **{
                name: receipt[name]
                for name in ("hash", "revision", "revision_id", "size", "acceptance_position")
            },
        }

    try:
        with (
            ThreadPoolExecutor(max_workers=2) as workers,
            receipts.open("a", encoding="utf-8") as output,
        ):
            while done.keys() != EXPECTED:
                pending = [a for a in available(run) if ADDRESS.fullmatch(a)[1] not in done]
                for row in workers.map(read, pending):
                    accept(row)
                    output.write(json.dumps(row, separators=(",", ":")) + "\n")
                output.flush()
                if done.keys() != EXPECTED:
                    time.sleep(25)
    finally:
        for client in clients:
            client.http.close()
    assert len({r["revision_id"] for r in done.values()}) == len(EXPECTED)
    save(
        folder / "all-leaves.json",
        {
            "run": run,
            "count": len(done),
            "distinct_revisions": len(done),
            "sha256_of_receipts": hashlib.sha256(receipts.read_bytes()).hexdigest(),
            "bytes_per_leaf": 5,
            "first": done["k0001"],
            "last": done["k2046"],
        },
    )


def compare(run, folder):
    receipt_file = folder / "leaf-reads.ndjson"
    leaves = {
        r["key"]: r
        for line in receipt_file.read_text(encoding="utf-8").splitlines()
        if (r := json.loads(line))
    }
    collection = json.loads((folder / "independent-results.json").read_bytes())
    rows = collection["members"]
    assert sorted(EXPECTED) == [r["key"] for r in rows] and leaves.keys() == EXPECTED
    for row in rows:
        assert row["status"] == "accepted"
        leaf = leaves[row["key"]]
        head = row["outputs"]["out"]
        assert head["attempt"] == 1 and head["media_type"] == "text/plain"
        assert all(
            head[name] == leaf[name]
            for name in ("revision", "revision_id", "hash", "size", "address")
        )
        assert head["hash"] == "sha256:" + hashlib.sha256(leaf["bytes"].encode()).hexdigest()
    save(
        folder / "all-selections.json",
        {
            "run": run,
            "verified_keys": len(EXPECTED),
            "distinct_selected_revisions": len({r["revision_id"] for r in leaves.values()}),
            "collection_revision": collection["revision"],
            "leaf_receipts_sha256": hashlib.sha256(receipt_file.read_bytes()).hexdigest(),
        },
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    action = compare if args.compare else audit
    action(args.run, args.out / "map-wide" / args.run)
