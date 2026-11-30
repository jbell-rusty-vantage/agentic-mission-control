"""The Signal ingress process, `python -m mission_control.bootstrap.ingress_process` (01, 7.8, 9.5).

A process of its own that is always on, locally as deployed (R-01-7; FV-D169): it will accept calls
from outside systems only, through the login `mc_ingress` and no other. At build step 1 it answers
nothing on `MC_INGRESS_BIND` but its health check: its endpoint is 16's, at build step 5, with the
quarantine bucket's check. Today's `bootstrap/ingress.py` waits for 16 beside it.
"""

from __future__ import annotations

import sys

from mission_control.adapters.postgres.scope import AsyncpgLoginPool
from mission_control.adapters.postgres.wrappers import functions
from mission_control.application.edge.startup import startup_checks
from mission_control.bootstrap.serving import run_process, start
from mission_control.bootstrap.settings import BINDS, ProcessSettings
from mission_control.domain.surface.edge_types import ProcessName, Refusal
from mission_control.interfaces.http.health import Health, make_app
from mission_control.release import CONTRACT_BELOW, CONTRACT_MIN

PROCESS: ProcessName = "ingress"


async def serve(settings: ProcessSettings) -> int:
    pool = AsyncpgLoginPool("mc_ingress", settings.login_url("mc_ingress"))
    health = Health()

    async def startup() -> tuple[Refusal, ...]:
        return await startup_checks(
            PROCESS,
            (pool,),
            (),
            environment=settings.values,
            read_version=functions.contract_version,
            minimum=CONTRACT_MIN,
            below=CONTRACT_BELOW,
        )

    try:
        return await run_process(make_app(health), settings.text(BINDS[PROCESS]), health, startup)
    finally:
        await pool.close()


def main() -> int:
    return start(PROCESS, serve)


if __name__ == "__main__":
    sys.exit(main())
