"""Gather ordered operations and retain an uncertain commit for an identical retry."""

import asyncio
import json
from collections.abc import Sequence
from logging import Logger
from uuid import UUID, uuid4

from mission_control.application.ports.blob_custody_port import BlobScope
from mission_control.application.ports.session_recorder_port import (
    ClaimedBatch,
    DriverClaim,
    DriverSuperseded,
    SessionRecorderPort,
)
from mission_control.domain.engine.compiler.compile_types import Address
from mission_control.domain.engine.scheduler.state import RunId
from mission_control.domain.engine.unit_wire import UnitRef
from mission_control.domain.json_value import JsonValue
from mission_control.domain.record.entry_types import AppendResult, RecordError
from mission_control.domain.surface.edge_types import TenantId

Operation = dict[str, JsonValue]


class EntryBatch:
    def __init__(
        self,
        port: SessionRecorderPort,
        unit: UnitRef,
        session: int,
        sub: str | None,
        log: Logger,
        max_ops: int,
        max_bytes: int,
    ) -> None:
        self.port = port
        self.unit = unit
        self.scope = BlobScope(TenantId(unit.tenant), unit.application)
        self.session = session
        self.sub = sub
        self.log = log
        self.max_ops = max_ops
        self.max_bytes = max_bytes
        self.pending: list[Operation] = []
        self.size = 2
        self.owner: DriverClaim | None = None
        self.superseded = False
        self.sending: tuple[UUID | ClaimedBatch, list[Operation]] | None = None
        self.reopened: dict[str, int] = {}
        self.owned: dict[str, int] = {}
        self.gather_lock = asyncio.Lock()
        self.error: RecordError | None = None
        self.lock = asyncio.Lock()

    def check(self) -> None:
        if self.error is not None:
            raise RecordError("SINK_FAILED", {"code": self.error.code}) from self.error

    def fail(self, error: RecordError) -> None:
        self.error = error
        self.pending.clear()
        self.sending = None

    async def gather(self, ops: Sequence[Operation]) -> None:
        async with self.gather_lock:
            self.check()
            if self.superseded:
                raise DriverSuperseded
            # Allow space for the reopened count that is resolved after the previous commit.
            size = sum(len(json.dumps(op, ensure_ascii=False).encode("utf-8")) + 24 for op in ops)
            while self.pending and (
                len(self.pending) + len(ops) > self.max_ops or self.size + size > self.max_bytes
            ):
                await self.flush()
            self.pending.extend(ops)
            self.size += size

    def _resolve_counts(self) -> None:
        opened = set()
        for op in self.pending:
            key = op.get("key")
            if isinstance(key, str):
                if op["op"] == "open":
                    opened.add(key)
                elif op["op"] in ("close", "abandon"):
                    op["reopened"] = None if key in opened else self.reopened.get(key)

    async def flush(self) -> AppendResult | None:
        async with self.lock:
            self.check()
            if self.superseded:
                return None
            if self.sending is None:
                if not self.pending:
                    return None
                self._resolve_counts()
                observed = {
                    key: self.owned[key]
                    for op in self.pending
                    if isinstance(key := op.get("key"), str) and key in self.owned
                }
                identity = uuid4()
                submission = (
                    ClaimedBatch(identity, self.owner, observed) if self.owner else identity
                )
                self.sending = submission, self.pending
                self.pending, self.size = [], 2
            batch_id, batch = self.sending
            try:
                reply = await self.port.append_entries(
                    self.scope,
                    RunId(self.unit.run_id),
                    Address(self.unit.address),
                    self.unit.attempt,
                    self.session,
                    self.sub,
                    batch_id,
                    batch,
                )
            except DriverSuperseded:
                # The database definitively rejected this batch. The activity flushes once
                # more after drive returns, including on worker cancellation.
                self.superseded = True
                self.sending = None
                self.pending.clear()
                self.size = 2
                raise
            except RecordError as exc:
                self.fail(exc)
                raise
            self.sending = None
            self.reopened.update({entry.key: entry.reopened for entry in reply.entries})
            # A late insert or reopen can immediately be repeated by the current driver
            # at the same generation. Only an active claim can acquire future ownership.
            if isinstance(batch_id, ClaimedBatch) and not batch_id.attempts:
                self.owned.update({entry.key: entry.reopened for entry in reply.entries})
            for op in reply.ops:
                if op.outcome == "stale" or op.differs:
                    self.log.warning(
                        "session batch %s key %s outcome %s differs=%s",
                        reply.batch_id,
                        op.key,
                        op.outcome,
                        op.differs,
                    )
            return reply

    async def drain(self) -> None:
        while await self.flush() is not None:
            pass
