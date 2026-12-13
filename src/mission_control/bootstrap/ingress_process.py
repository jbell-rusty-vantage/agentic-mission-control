"""The Signal ingress process, `python -m mission_control.bootstrap.ingress_process` (01, 7.8, 9.5).

Accept only a signed correlation hint from the installed KS issuer when configured.
Only a worker retrieving the disposition with a fresh credential may settle an attempt.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from time import time

from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import BaseRoute, Route

from mission_control.adapters.knowledge.operations import WakeVerifier
from mission_control.adapters.postgres.scope import AsyncpgLoginPool
from mission_control.adapters.temporal.temporal_client import TemporalClient
from mission_control.application.run.knowledge_port import KnowledgeFailure
from mission_control.bootstrap.process_settings import BINDS, ProcessSettings
from mission_control.bootstrap.serving import make_startup_checks, run_entry_point, run_process
from mission_control.domain.engine.temporal_names import (
    derive_run_workflow_id,
    derive_unit_workflow_id,
)
from mission_control.domain.surface.edge_types import ProcessName
from mission_control.interfaces.http.health import Health, make_app

PROCESS: ProcessName = "ingress"


def wake_routes(settings: ProcessSettings) -> list[BaseRoute]:
    path = settings.values.get("MC_KNOWLEDGE_WAKE_FILE")
    if not path:
        return []
    grant = json.loads(Path(path).read_bytes())
    verifier = WakeVerifier(grant)
    temporal = TemporalClient(grant["temporal"], grant["namespace"], 5)

    async def wake(request: Request) -> Response:
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > 8192:
                return Response(status_code=413)
            body.extend(chunk)
        try:
            run, address, attempt, correlation = verifier.verify(bytes(body), int(time()))
        except KnowledgeFailure:
            return Response(status_code=403)
        run_id = derive_run_workflow_id(settings.installation, grant["mc_application"], run)
        target = derive_unit_workflow_id(run_id, address, attempt)
        if not await temporal.wake_knowledge(target, correlation, attempt):
            return Response(status_code=503)
        return Response(status_code=202)

    return [Route("/v1/knowledge-wake", wake, methods=["POST"])]


async def serve(settings: ProcessSettings) -> int:
    pool = AsyncpgLoginPool("mc_ingress", settings.login_url("mc_ingress"))
    health = Health()
    try:
        bind = settings.text(BINDS[PROCESS])
        startup = make_startup_checks(PROCESS, (pool,))
        return await run_process(
            PROCESS, make_app(health, wake_routes(settings)), bind, health, startup
        )
    finally:
        await pool.close()


def main() -> int:
    return run_entry_point(PROCESS, serve)


if __name__ == "__main__":
    sys.exit(main())
