"""Temporal failure and retry contract of the tick activity."""

from temporalio import activity
from temporalio.exceptions import ApplicationError

from mission_control.application.engine.tick import RunNotActive, RunUnknown, Tick
from mission_control.application.ports.run_ledger_port import LedgerRefusal
from mission_control.domain.engine.engine_errors import (
    NotBuilt,
    PlanError,
    SchedulerVersionUnserved,
)
from mission_control.domain.engine.unit_wire import TickInput, WorkList


class TickActivity:
    def __init__(self, tick: Tick) -> None:
        self.tick = tick

    @activity.defn(name="tick")
    async def run(self, inp: TickInput) -> WorkList:
        try:
            return await self.tick.run(inp)
        except SchedulerVersionUnserved as error:
            raise ApplicationError(str(error), type="SCHEDULER_VERSION_UNSERVED") from error
        except LedgerRefusal as error:
            raise ApplicationError(error.code, type=error.code, non_retryable=True) from error
        except (RunUnknown, RunNotActive, PlanError, NotBuilt) as error:
            codes = {
                RunUnknown: "RUN_UNKNOWN",
                RunNotActive: "RUN_NOT_ACTIVE",
                PlanError: "PLAN_ERROR",
                NotBuilt: "NOT_BUILT",
            }
            code = codes[type(error)]
            raise ApplicationError(code, type=code, non_retryable=True) from error
