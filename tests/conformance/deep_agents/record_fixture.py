"""The scripted adapter joined to PostgreSQL checkpoints, the recorder and Blob custody."""

import logging
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib.resources import files
from pathlib import Path
from types import SimpleNamespace

from mission_control.adapters.postgres.postgres_session_recorder import PostgresSessionRecorder
from mission_control.adapters.postgres.scope import AsyncpgLoginPool
from mission_control.adapters.providers.deep_agents.adapter import DeepAgentsAdapter
from mission_control.adapters.providers.deep_agents.checkpoint_store import (
    CheckpointStore,
)
from mission_control.application.engine.session_collaborators import (
    EntrySubmitDesk,
    FixedWindowKeeper,
    UnmeteredBudget,
)
from mission_control.application.ports.blob_custody_port import BlobScope
from mission_control.application.ports.provider_port import BoundaryState
from mission_control.application.record.blob_custody import BlobCustody
from mission_control.application.record.session_recorder import SessionRecorder
from mission_control.bootstrap.process_settings import read_settings
from mission_control.bootstrap.serving import build_object_storage
from mission_control.domain.engine.scheduler.state import RunId
from mission_control.domain.engine.unit_wire import UnitRef
from mission_control.domain.record.redaction import load_redaction_patterns
from mission_control.domain.surface.edge_types import TenantId


class ActiveBoundary:
    async def at_boundary(self, boundary, known):
        return BoundaryState("active", ())


@dataclass
class RealProvider:
    unit: UnitRef
    pool: AsyncpgLoginPool
    scope: BlobScope
    adapter: DeepAgentsAdapter
    recorder: SessionRecorder
    custody: BlobCustody

    async def entries(self, session: int):
        address = f"{self.unit.address}/attempt:{self.unit.attempt}/session:{session}"
        return await self.recorder.port.session_entries(
            self.scope, RunId(self.unit.run_id), address, None, 1000
        )

    def context(self, cfg, session: int):
        sink = self.recorder.sink(self.unit, session, provider="provider:deep_agents")
        return SimpleNamespace(
            repair=(),
            repair_number=0,
            release=None,
            driver=(1, 1),
            segment_s=60,
            record=sink,
            entries=sink.entries,
            mailbox=ActiveBoundary(),
            keeper=FixedWindowKeeper(),
            budget=UnmeteredBudget(),
            broker=None,
            outputs=EntrySubmitDesk(cfg, set()),
            beat=lambda point: None,
            cancelled=lambda: False,
        )


@asynccontextmanager
async def real_provider(env: dict[str, str], unit: UnitRef):
    settings = read_settings("work", env)
    pool = AsyncpgLoginPool("mc_unit", settings.login_url("mc_unit"))
    custody, _, close_storage = build_object_storage("work", settings, pool)
    try:
        rows = PostgresSessionRecorder(pool)
        patterns = load_redaction_patterns(
            Path(str(files("mission_control.domain.record") / "redaction_patterns.toml"))
        )
        recorder = SessionRecorder(
            rows,
            custody,
            patterns,
            lambda: datetime.now(UTC),
            logging.getLogger("conformance.record"),
        )
        store = CheckpointStore(pool, custody)
        adapter = DeepAgentsAdapter(custody, store, settings.production)
        yield RealProvider(
            unit,
            pool,
            BlobScope(TenantId(unit.tenant), unit.application),
            adapter,
            recorder,
            custody,
        )
    finally:
        await pool.close()
        await close_storage()
