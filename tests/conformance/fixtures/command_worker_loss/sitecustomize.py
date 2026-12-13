"""Disposable worker instrumentation used only on an explicitly armed command/read attempt."""

import json
import os
from pathlib import Path

from mission_control.adapters.postgres.postgres_run_ledger import PostgresRunLedger


def install(folder):
    claim = PostgresRunLedger.claim_commands
    apply = PostgresRunLedger.mark_command_applied

    def crash(point, unit, session, token, details):
        marker = folder / "arm.json"
        if not marker.exists():
            return
        arm = json.loads(marker.read_bytes())
        if (str(unit.run_id), unit.address, unit.attempt, session, point) != (
            arm["run_id"],
            arm.get("address", "read"),
            1,
            1,
            arm["point"],
        ):
            return
        proof = {
            "point": point,
            "unit": {
                "tenant": str(unit.tenant),
                "application": unit.application,
                "run_id": str(unit.run_id),
                "address": unit.address,
                "attempt": unit.attempt,
            },
            "generation": session,
            "claimant": str(token),
            "pid": os.getpid(),
            **details,
        }
        with (folder / "lost.json").open("x", encoding="utf8") as receipt:
            json.dump(proof, receipt)
            receipt.flush()
            os.fsync(receipt.fileno())
        os._exit(86)

    async def after_claim(self, unit, session, token, driver, known):
        result = await claim(self, unit, session, token, driver, known)
        if isinstance(result, list) and result and result[0]["state"] == "accepted":
            crash(
                "claim", unit, session, token, {"driver": driver, "received": result[0]["received"]}
            )
        return result

    async def after_apply(self, unit, session, received, token, boundary):
        result = await apply(self, unit, session, received, token, boundary)
        if result.get("state") == "applied":
            crash(
                "apply",
                unit,
                session,
                token,
                {"received": received, "boundary": boundary, "result": result},
            )
        return result

    PostgresRunLedger.claim_commands = after_claim
    PostgresRunLedger.mark_command_applied = after_apply


if os.environ.get("STEERING_LOSS_FIXTURE"):
    install(Path(os.environ["STEERING_LOSS_FIXTURE"]))
