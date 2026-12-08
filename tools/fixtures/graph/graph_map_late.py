"""Replay a surplus member's late completion and reopen the unchanged collection."""

import argparse
import asyncio
import json
from pathlib import Path
from uuid import UUID

from tools.dev.runs import Client
from tools.fixtures.graph.graph_session import ROOT, save
from tools.fixtures.graph.provision_catalog_fixture import require
from tools.fixtures.graph.reopen_graph_handoff import reopen

from mission_control.adapters.local.missionctl_profile import read_profile_file
from mission_control.adapters.postgres.postgres_run_ledger import PostgresRunLedger
from mission_control.adapters.postgres.scope import AsyncpgLoginPool
from mission_control.application.ports.run_ledger_port import LedgerRefusal
from mission_control.domain.engine.canonical_json import hash_bytes
from mission_control.domain.engine.scheduler.state import SavedOutput
from mission_control.domain.engine.unit_wire import UnitRef
from mission_control_db_contract.disposable import read_env_file


async def replay(tenant, run_id, address, attempt, value):
    env = read_env_file(ROOT / "deployments/local/.generated/local.env")
    pool = AsyncpgLoginPool("mc_unit", env["MC_DATABASE_URL_UNIT"])
    unit = UnitRef(tenant, "ai-engineer", run_id, address, attempt)
    try:
        ledger = PostgresRunLedger(pool)
        late = SavedOutput("out", hash_bytes(value), len(value), "text/plain", {})
        try:
            first = await ledger.settle_unit_attempt(unit, "complete", (late,))
            require(first is False, "A late completion unexpectedly wrote a result")
            return {"disposition": "already_settled", "first": first, "proposed_digest": late.hash}
        except LedgerRefusal as error:
            require(error.code == "SETTLEMENT_CONFLICT", "Unexpected late-completion refusal")
            return {"disposition": error.code, "detail": error.detail, "proposed_digest": late.hash}
    finally:
        await pool.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    profile = ROOT / "deployments/local/.generated/profile/.missionctl/belllabs-local.json"
    folder = args.out / "map-first" / args.run_id

    def read():
        client = Client(read_profile_file(profile))
        try:
            revision, body = reopen(client, args.run_id, "fan", "results")
            rows = json.loads(body)
            units = client.read("list_units", {"run_id": args.run_id, "limit": 25})["units"]
            unit = next(u for u in units if u["status"] == "cancelled" and u["attempt"] == 1)
            return {
                "run": client.read("show_run", {"run_id": args.run_id}),
                "revision": revision,
                "rows": rows,
                "surplus": unit,
            }
        finally:
            client.http.close()

    before = read()
    loser = before["surplus"]
    key = loser["address"].split("/item:", 1)[1].split("/", 1)[0]
    require(
        loser["reason"] == "surplus" and loser["settlement"] == "stopped", "Member is not surplus"
    )
    value = key.encode()
    # This is the same worker ledger method used by the settling activity. A completion can
    # arrive after a stop even if the provider had already constructed its output bytes.
    tenant = UUID("1a3f4389-2f58-45a5-bf51-826cf419ea59")
    result = asyncio.run(
        replay(tenant, UUID(args.run_id), loser["address"], loser["attempt"], value)
    )
    after = read()
    require(after == before, "Late completion changed the committed decision, member or export")
    save(
        folder / "late-completion.json",
        {
            "before": before,
            "late_result": result,
            "after": after,
            "unchanged": True,
            "verified_by": "fresh public clients before and after",
        },
    )


if __name__ == "__main__":
    main()
