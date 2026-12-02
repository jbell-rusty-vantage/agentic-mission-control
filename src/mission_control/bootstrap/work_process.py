"""The work process, `python -m mission_control.bootstrap.work_process` (01, 7.8 and 9.5).

It will hold every agent session, operator, effect and batch, and serve the queue classes `agent`,
`sandbox`, `compute`, `effect` and `maintenance` (R-01-5). At build step 1 it serves nothing but its
health check on `MC_WORK_HEALTH_BIND` (R-01-2): it starts, runs its checks (the database, the
contract version, then the object storage check, as the API's), and connects to Temporal, waiting
for it while it is absent. It polls from build step 2. It connects to the database with `mc_unit`
alone (R-01-17). A second work process on one machine is given its own `MC_WORK_HEALTH_BIND`.
"""

from __future__ import annotations

import sys

from mission_control.adapters.postgres.scope import AsyncpgLoginPool
from mission_control.adapters.temporal.temporal_client import TemporalClient
from mission_control.application.edge.show_status import PROBE_SECONDS
from mission_control.bootstrap.process_settings import BINDS, ProcessSettings
from mission_control.bootstrap.provider_settings import configured_table
from mission_control.bootstrap.serving import object_storage_of, run_process, start, startup_of
from mission_control.domain.engine.compiler import release_registries
from mission_control.domain.surface.edge_types import ProcessName
from mission_control.interfaces.http.health import Health, make_app

PROCESS: ProcessName = "work"


async def serve(settings: ProcessSettings) -> int:
    configured_table(PROCESS, settings, release_registries())
    pool = AsyncpgLoginPool("mc_unit", settings.login_url("mc_unit"))
    temporal = TemporalClient(
        settings.text("MC_TEMPORAL_ADDRESS"), settings.text("MC_TEMPORAL_NAMESPACE"), PROBE_SECONDS
    )
    _custody, check, close_storage = object_storage_of(PROCESS, settings, pool)
    health = Health()

    async def connect() -> None:
        await temporal.wait_connected()

    try:
        bind = settings.text(BINDS[PROCESS])
        startup = startup_of(PROCESS, (pool,), (check,))
        return await run_process(PROCESS, make_app(health), bind, health, startup, connect)
    finally:
        await pool.close()
        await close_storage()


def main() -> int:
    return start(PROCESS, serve)


if __name__ == "__main__":
    sys.exit(main())
