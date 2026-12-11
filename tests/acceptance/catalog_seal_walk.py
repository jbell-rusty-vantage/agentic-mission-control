"""Read sealed stage bytes using the same custody boundary as the worker."""

import hashlib
import json
from uuid import UUID

from mission_control.adapters.postgres.scope import AsyncpgLoginPool
from mission_control.bootstrap.process_settings import read_settings
from mission_control.bootstrap.serving import build_object_storage
from mission_control.domain.surface.edge_types import TenantId


async def reopen(env, tenant, digest):
    from mission_control.domain.agents.agent_configuration import (
        encode_agent_config,
        parse_agent_config,
    )

    pool = AsyncpgLoginPool("mc_api", env["MC_DATABASE_URL_API"])
    try:
        custody, _, close = build_object_storage("api", read_settings("api", env), pool)
        try:
            data = await custody.get(TenantId(UUID(str(tenant))), digest)
        finally:
            await close()
    finally:
        await pool.close()
    assert "sha256:" + hashlib.sha256(data).hexdigest() == digest
    assert encode_agent_config(parse_agent_config(data)) == data
    return json.loads(data)
