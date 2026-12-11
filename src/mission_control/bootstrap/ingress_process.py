"""The Signal ingress process, `python -m mission_control.bootstrap.ingress_process` (01, 7.8, 9.5).

A process of its own that is always on, locally as deployed (R-01-7; FV-D169): it will accept calls
from outside systems only, through the login `mc_ingress` and no other. At build step 1 it answers
nothing on `MC_INGRESS_BIND` but its health check: its endpoint is 16's, at build step 5, with the
quarantine bucket's check. Today's `bootstrap/ingress.py` waits for 16 beside it.
"""

from __future__ import annotations

import sys

from mission_control.adapters.postgres.scope import AsyncpgLoginPool
from mission_control.bootstrap.process_settings import BINDS, ProcessSettings
from mission_control.bootstrap.serving import make_startup_checks, run_entry_point, run_process
from mission_control.domain.surface.edge_types import ProcessName
from mission_control.interfaces.http.health import Health, make_app

PROCESS: ProcessName = "ingress"


async def serve(settings: ProcessSettings) -> int:
    pool = AsyncpgLoginPool("mc_ingress", settings.login_url("mc_ingress"))
    health = Health()
    try:
        bind = settings.text(BINDS[PROCESS])
        startup = make_startup_checks(PROCESS, (pool,))
        return await run_process(PROCESS, make_app(health), bind, health, startup)
    finally:
        await pool.close()


def main() -> int:
    return run_entry_point(PROCESS, serve)


if __name__ == "__main__":
    sys.exit(main())
