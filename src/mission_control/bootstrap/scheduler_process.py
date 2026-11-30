"""The scheduler process, `python -m mission_control.bootstrap.scheduler_process` (01, 7.8 and 9.5).

It will hold the run workflows and the scope workflows, the tick, the Outbox dispatcher, the Signal
ingress drainer and the View builder's worker, and never an agent session (R-01-4, R-01-8). At build
step 1 it serves nothing but its health check on `MC_SCHEDULER_HEALTH_BIND` (R-01-2): it starts,
runs its checks, and connects to Temporal, waiting for it while it is absent. It polls its queue
class from build step 2, when 05 registers the run workflow. It connects to the database with
`mc_decider`, `mc_dispatcher`, `mc_views` and `mc_drainer` (R-01-17), and holds no object storage
credential and imports nothing of `adapters/storage/` (R-01-18; SD-103).
"""

from __future__ import annotations

import sys

from mission_control.adapters.postgres.scope import AsyncpgLoginPool
from mission_control.adapters.postgres.wrappers import functions
from mission_control.adapters.temporal.temporal_client import TemporalClient
from mission_control.application.edge.show_status import PROBE_SECONDS
from mission_control.application.edge.startup import PROCESS_LOGINS, startup_checks
from mission_control.bootstrap.serving import run_process, start
from mission_control.bootstrap.settings import BINDS, ProcessSettings
from mission_control.domain.surface.edge_types import ProcessName, Refusal
from mission_control.interfaces.http.health import Health, make_app
from mission_control.release import CONTRACT_BELOW, CONTRACT_MIN

PROCESS: ProcessName = "scheduler"


async def serve(settings: ProcessSettings) -> int:
    pools = tuple(
        AsyncpgLoginPool(login, settings.login_url(login)) for login in PROCESS_LOGINS[PROCESS]
    )
    temporal = TemporalClient(
        settings.text("MC_TEMPORAL_ADDRESS"), settings.text("MC_TEMPORAL_NAMESPACE"), PROBE_SECONDS
    )
    health = Health()

    async def startup() -> tuple[Refusal, ...]:
        return await startup_checks(
            PROCESS,
            pools,
            (),
            environment=settings.values,
            read_version=functions.contract_version,
            minimum=CONTRACT_MIN,
            below=CONTRACT_BELOW,
        )

    async def connect() -> None:
        await temporal.wait_connected()

    try:
        bind = settings.text(BINDS[PROCESS])
        return await run_process(make_app(health), bind, health, startup, connect)
    finally:
        for pool in pools:
            await pool.close()


def main() -> int:
    return start(PROCESS, serve)


if __name__ == "__main__":
    sys.exit(main())
