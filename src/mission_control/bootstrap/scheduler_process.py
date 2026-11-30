"""The scheduler process, `python -m mission_control.bootstrap.scheduler_process` (01, 7.8 and 9.5).

It will hold the run workflows and the scope workflows, the tick, the Outbox dispatcher, the Signal
ingress drainer and the View builder's worker, and never an agent session (R-01-4, R-01-8). At build
step 1 it serves nothing but its health check on `MC_SCHEDULER_HEALTH_BIND` (R-01-2): it starts,
runs its checks, and connects to Temporal, waiting for it while it is absent. It polls its queue
class from build step 2, when 05 registers the run workflow. It connects to the database with
`mc_decider`, `mc_dispatcher`, `mc_views` and `mc_drainer` (R-01-17), and holds no object storage
credential (R-01-18).
"""

from __future__ import annotations

import asyncio
import os
import sys

from mission_control.adapters.postgres.scope import AsyncpgLoginPool
from mission_control.adapters.postgres.wrappers import functions
from mission_control.adapters.temporal.temporal_client import TemporalClient
from mission_control.application.edge.startup import refusal_line, settings_refusals, startup_checks
from mission_control.bootstrap.settings import read_process_settings
from mission_control.domain.surface.edge_types import ProcessName, Refusal
from mission_control.interfaces.http.health import Health, configure_log, make_app, run_process
from mission_control.release import CONTRACT_BELOW, CONTRACT_MIN

PROCESS: ProcessName = "scheduler"


async def serve(environment: dict[str, str]) -> int:
    settings = read_process_settings(PROCESS, environment)
    pools = tuple(AsyncpgLoginPool(login, url) for login, url in settings.database_urls.items())
    assert settings.temporal_address is not None and settings.temporal_namespace is not None
    temporal = TemporalClient(settings.temporal_address, settings.temporal_namespace)
    health = Health()

    async def startup() -> tuple[Refusal, ...]:
        return await startup_checks(
            PROCESS,
            pools,
            (),
            environment=environment,
            read_version=functions.contract_version,
            minimum=CONTRACT_MIN,
            below=CONTRACT_BELOW,
        )

    async def connect() -> None:
        await temporal.wait_connected()

    try:
        return await run_process(make_app(health), settings.bind, health, startup, connect)
    finally:
        for pool in pools:
            await pool.close()


def main() -> int:
    configure_log()
    environment = dict(os.environ)
    refused = settings_refusals(PROCESS, environment)
    if refused:
        sys.stderr.write(refusal_line(refused) + "\n")
        return 1
    return asyncio.run(serve(environment))


if __name__ == "__main__":
    sys.exit(main())
