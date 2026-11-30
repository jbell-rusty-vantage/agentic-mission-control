"""The work process, `python -m mission_control.bootstrap.work_process` (01, 7.8 and 9.5).

It will hold every agent session, operator, effect and batch, and serve the queue classes `agent`,
`sandbox`, `compute`, `effect` and `maintenance` (R-01-5). At build step 1 it serves nothing but its
health check on `MC_WORK_HEALTH_BIND` (R-01-2): it starts, runs its checks (the database, the
contract version, then the object storage check, as the API's), and connects to Temporal, waiting
for it while it is absent. It polls from build step 2. It connects to the database with `mc_unit`
alone (R-01-17). A second work process on one machine is given its own `MC_WORK_HEALTH_BIND`.
"""

from __future__ import annotations

import asyncio
import os
import sys

from mission_control.adapters.postgres.scope import AsyncpgLoginPool
from mission_control.adapters.postgres.wrappers import functions
from mission_control.adapters.storage.object_storage_probe import ObjectStorageProbe
from mission_control.adapters.temporal.temporal_client import TemporalClient
from mission_control.application.edge.edge_codes import edge_refusal
from mission_control.application.edge.startup import (
    NamedCheck,
    refusal_line,
    settings_refusals,
    startup_checks,
)
from mission_control.bootstrap.settings import read_process_settings
from mission_control.domain.surface.edge_types import ProcessName, Refusal
from mission_control.interfaces.http.health import Health, configure_log, make_app, run_process
from mission_control.release import CONTRACT_BELOW, CONTRACT_MIN

PROCESS: ProcessName = "work"


async def serve(environment: dict[str, str]) -> int:
    settings = read_process_settings(PROCESS, environment)
    pool = AsyncpgLoginPool("mc_unit", settings.database_urls["mc_unit"])
    assert settings.temporal_address is not None and settings.temporal_namespace is not None
    assert settings.object_storage is not None
    temporal = TemporalClient(settings.temporal_address, settings.temporal_namespace)
    object_storage = ObjectStorageProbe(settings.object_storage)
    health = Health()

    async def object_storage_check() -> Refusal | None:
        """The object storage check of build step 1 (7.8); 07's Blob custody's from step 2."""
        if await object_storage.reachable():
            return None
        return edge_refusal("STORE_UNAVAILABLE", PROCESS, reason="object_storage")

    async def startup() -> tuple[Refusal, ...]:
        return await startup_checks(
            PROCESS,
            (pool,),
            (NamedCheck("object_storage", object_storage_check),),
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
        await pool.close()
        await object_storage.close()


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
