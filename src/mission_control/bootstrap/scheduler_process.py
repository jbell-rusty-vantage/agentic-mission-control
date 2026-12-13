"""The scheduler process, `python -m mission_control.bootstrap.scheduler_process` (01, 7.8 and 9.5).

Serves the health check, polls the installation's scheduler queue for run workflows and executes
the tick through the mc_decider database login. The other scheduler logins belong to the Outbox
dispatcher, the Signal ingress drainer and the View builder (R-01-17).
"""

from __future__ import annotations

import sys
from datetime import UTC, datetime

from mission_control.adapters.postgres.postgres_run_ledger import PostgresRunLedger
from mission_control.adapters.postgres.scope import AsyncpgLoginPool
from mission_control.adapters.temporal.runtime.worker_composition import (
    build_scheduler_worker,
    serve_worker,
)
from mission_control.adapters.temporal.temporal_client import TemporalClient
from mission_control.application.edge.settings_schema import PROCESS_LOGINS
from mission_control.application.edge.show_status import PROBE_SECONDS
from mission_control.application.engine.tick import Tick
from mission_control.bootstrap.knowledge import knowledge_stage
from mission_control.bootstrap.process_settings import BINDS, ProcessSettings
from mission_control.bootstrap.serving import (
    build_object_storage,
    make_startup_checks,
    run_entry_point,
    run_process,
)
from mission_control.domain.engine.expressions import CelExpressionEvaluator
from mission_control.domain.engine.scheduler.scheduler import Scheduler
from mission_control.domain.surface.edge_types import ProcessName
from mission_control.interfaces.http.health import Health, make_app
from mission_control.release import RELEASE

PROCESS: ProcessName = "scheduler"


async def serve(settings: ProcessSettings) -> int:
    pools = tuple(
        AsyncpgLoginPool(login, settings.login_url(login)) for login in PROCESS_LOGINS[PROCESS]
    )
    temporal = TemporalClient(
        settings.text("MC_TEMPORAL_ADDRESS"), settings.text("MC_TEMPORAL_NAMESPACE"), PROBE_SECONDS
    )
    health = Health()
    decider = next(p for p in pools if p.login == "mc_decider")
    custody, storage_check, close_storage = build_object_storage(PROCESS, settings, decider)

    async def connect() -> None:
        client = await temporal.wait_connected()
        installation = settings.text("MC_INSTALLATION")
        tick = Tick(
            PostgresRunLedger(decider),
            Scheduler(CelExpressionEvaluator()),
            installation,
            lambda: datetime.now(UTC),
            custody,
            knowledge_stage(settings, custody),
        )
        worker = build_scheduler_worker(client, installation, RELEASE, tick)
        await serve_worker(worker, client, installation, RELEASE)

    try:
        bind = settings.text(BINDS[PROCESS])
        return await run_process(
            PROCESS,
            make_app(health),
            bind,
            health,
            make_startup_checks(PROCESS, pools, (storage_check,)),
            connect,
        )
    finally:
        await close_storage()
        for pool in pools:
            await pool.close()


def main() -> int:
    return run_entry_point(PROCESS, serve)


if __name__ == "__main__":
    sys.exit(main())
