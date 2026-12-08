"""Register the compute activity on the compute queue."""

from temporalio import activity

from mission_control.application.engine.compute_activity import ComputeActivity
from mission_control.domain.engine.unit_wire import SettlementClass, UnitStart


class ComputeRegistration:
    def __init__(self, compute: ComputeActivity) -> None:
        self.compute = compute

    @activity.defn(name="unit.compute")
    async def run(self, start: UnitStart) -> SettlementClass:
        return await self.compute.run(start)
