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
from mission_control.adapters.postgres.wrappers import functions
from mission_control.adapters.storage.object_storage_probe import (
    KEY_FILE,
    ObjectStorageEndpoint,
    ObjectStorageProbe,
)
from mission_control.adapters.temporal.temporal_client import TemporalClient
from mission_control.application.edge.edge_codes import request_invalid
from mission_control.application.edge.show_status import PROBE_SECONDS
from mission_control.application.edge.startup import object_storage_check, startup_checks
from mission_control.bootstrap.serving import RefusedToStart, run_process, start
from mission_control.bootstrap.settings import BINDS, ProcessSettings
from mission_control.domain.surface.edge_types import ProcessName, Refusal
from mission_control.interfaces.http.health import Health, make_app
from mission_control.release import CONTRACT_BELOW, CONTRACT_MIN

PROCESS: ProcessName = "work"


async def serve(settings: ProcessSettings) -> int:
    pool = AsyncpgLoginPool("mc_unit", settings.login_url("mc_unit"))
    temporal = TemporalClient(
        settings.text("MC_TEMPORAL_ADDRESS"), settings.text("MC_TEMPORAL_NAMESPACE"), PROBE_SECONDS
    )
    try:
        endpoint = ObjectStorageEndpoint.from_settings(settings.values)
    except (OSError, ValueError):
        path = settings.text(KEY_FILE)
        raise RefusedToStart(request_invalid(PROCESS, "document_unreadable", path=path)) from None
    object_storage = ObjectStorageProbe(endpoint, PROBE_SECONDS)
    health = Health()

    async def startup() -> tuple[Refusal, ...]:
        return await startup_checks(
            PROCESS,
            (pool,),
            (object_storage_check(PROCESS, object_storage.reachable),),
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
        await pool.close()
        await object_storage.close()


def main() -> int:
    return start(PROCESS, serve)


if __name__ == "__main__":
    sys.exit(main())
