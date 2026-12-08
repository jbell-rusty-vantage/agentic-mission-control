"""Dispatch a committed covered launch and deliver only its declared terminal exports."""

import json
from typing import Any, cast

from temporalio import activity
from temporalio.exceptions import ApplicationError

from mission_control.adapters.postgres.scope import LoginPool, Scope
from mission_control.adapters.postgres.wrappers import functions
from mission_control.adapters.temporal.run_starter import TemporalRunStarter
from mission_control.application.engine.compute_activity import record_compute_outputs
from mission_control.application.engine.covered_launch import CoveredInputRefused, CoveredLaunch
from mission_control.application.engine.map_results import subgraph_outputs
from mission_control.application.record.session_recorder import SessionRecorder
from mission_control.domain.engine.canonical_json import Hash, hash_bytes
from mission_control.domain.engine.unit_wire import RunInput, SettlementClass, UnitStart
from mission_control.domain.surface.edge_types import TenantId


class CallActivities:
    def __init__(
        self,
        launch: CoveredLaunch,
        starter: TemporalRunStarter,
        pool: LoginPool,
        recorder: SessionRecorder,
    ) -> None:
        self.launch = launch
        self.starter = starter
        self.pool = pool
        self.recorder = recorder

    @activity.defn(name="call.start")
    async def start(self, start: UnitStart) -> None:
        unit = start.unit
        try:
            child = await self.launch.start(start)
        except CoveredInputRefused as error:
            raise ApplicationError(
                str(error), type="CoveredInputRefused", non_retryable=True
            ) from error
        await self.starter.start(RunInput(child, unit.tenant, unit.application, ""))

    @activity.defn(name="call.cancel")
    async def cancel(self, start: UnitStart) -> bool:
        unit = start.unit
        child = await self.launch.cancel(unit)
        if child is None:
            return False
        # Recover a start that committed before its Temporal acknowledgement.
        await self.starter.start(RunInput(child, unit.tenant, unit.application, ""))
        await self.starter.wake_command(unit.application, child, "")
        return True

    async def _status(self, start: UnitStart) -> dict[str, Any]:
        unit = start.unit
        status = await functions.read_covered_result(
            self.pool,
            Scope(TenantId(unit.tenant), unit.application),
            unit.run_id,
            unit.address,
            unit.attempt,
        )
        if not isinstance(status, dict):
            raise ValueError("Covered run reservation disappeared")
        return status

    @activity.defn(name="call.ended")
    async def ended(self, start: UnitStart) -> bool:
        status: object = (await self._status(start))["status"]
        return status == "ended"

    @activity.defn(name="call.reconcile")
    async def reconcile(self, start: UnitStart) -> SettlementClass | None:
        status = await self._status(start)
        if status["status"] != "ended":
            return None
        if status["caller_settlement"] is not None:
            return cast(SettlementClass, status["caller_settlement"])
        if not status["caller_current"]:
            return "stopped"
        cause = status["terminal_cause"]
        if cause in ("stopped", "cancelled"):
            return "stopped"
        if cause == "failed":
            return "fault"
        if cause == "rejected":
            return "incomplete"
        if cause != "accepted":
            return "uncertain"
        if set(status["required_exports"]) - status["exports"].keys():
            return "fault"

        async def read(digest: str) -> bytes:
            data = await self.recorder.custody.get(TenantId(start.unit.tenant), Hash(digest))
            if hash_bytes(data) != digest:
                raise ValueError("Covered export failed its custody check")
            return data

        config = json.loads(await read(start.configuration_hash))
        values = await subgraph_outputs({"subgraph_exports": status["exports"]}, read)
        receipt = {
            "callee_run_id": status["callee_run_id"],
            "callee_position": status["position"],
            "publication_hash": config["callee"]["hash"],
            "exports": status["exports"],
            "plan_hash": start.plan_hash,
        }
        await record_compute_outputs(
            start, self.recorder, values, config["stage"]["outputs"], receipt
        )
        return "complete"
