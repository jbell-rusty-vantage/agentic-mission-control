"""The session log writer and the bounded read interface of 07 §7.2 and §7.6."""

import base64
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import replace
from datetime import datetime
from logging import Logger
from typing import Literal, cast
from uuid import UUID

from mission_control.application.ports.blob_custody_port import BlobScope
from mission_control.application.ports.faults import StoreUnavailable
from mission_control.application.ports.session_recorder_port import SessionRecorderPort
from mission_control.application.record.blob_custody import MEDIA_TYPE, BlobCustody, BlobTooLarge
from mission_control.application.record.entry_batch import EntryBatch, Operation
from mission_control.application.record.entry_reads import EntryReads
from mission_control.domain.engine.compiler.compile_types import Address
from mission_control.domain.engine.compiler.registry.compiler_registries import CompilerRegistries
from mission_control.domain.engine.compiler.registry.release_registries import release_registries
from mission_control.domain.engine.scheduler.state import RunId, SavedOutput
from mission_control.domain.engine.unit_wire import UnitRef
from mission_control.domain.json_value import JsonValue
from mission_control.domain.record.entry_body import decide_body
from mission_control.domain.record.entry_kinds import (
    ENTRY_KINDS,
    check_payload,
    fault_fingerprint,
    key_text,
)
from mission_control.domain.record.entry_types import (
    AbandonReason,
    AppendResult,
    CatalogUse,
    Content,
    EntryActor,
    EntryCause,
    EntryKey,
    EntryRow,
    EntryShapeError,
    Level,
    Phase,
    RecordError,
    StoredBody,
    Terms,
    Trust,
)
from mission_control.domain.record.redaction import RedactionPatterns, redact_facts
from mission_control.domain.surface.edge_types import TenantId

MAX_OPS = 500
MAX_BYTES = 2_097_152


class SessionRecorder(EntryReads):
    custody: BlobCustody

    def __init__(
        self,
        port: SessionRecorderPort,
        custody: BlobCustody,
        patterns: RedactionPatterns,
        clock: Callable[[], datetime],
        log: Logger,
        registries: CompilerRegistries | None = None,
        wake_command: Callable[[str, UUID, str], Awaitable[None]] | None = None,
    ) -> None:
        super().__init__(port, custody, patterns, registries or release_registries(), wake_command)
        self.clock = clock
        self.log = log

    def sink(
        self,
        unit: UnitRef,
        session: int,
        sub: str | None = None,
        *,
        provider: str | None,
        exact: Sequence[str] = (),
    ) -> "RecordSink":
        """`exact`: the values the session's activity resolved, each of 8 characters or more,
        which `redact` replaces with `[redacted]` before the patterns (10, 7.12, row 07)."""
        return RecordSink(self, unit, session, sub, provider, exact)

    async def list_submitted(self, unit: UnitRef) -> Sequence[SavedOutput]:
        return await self.port.attempt_outputs(
            BlobScope(TenantId(unit.tenant), unit.application),
            RunId(unit.run_id),
            Address(unit.address),
            unit.attempt,
        )


def _key(kind: str, key: EntryKey) -> str:
    try:
        return key_text(kind, key)
    except EntryShapeError as exc:
        code = "KIND_NOT_BUILT" if exc.reason == "KIND_NOT_BUILT" else "KEY_INVALID"
        raise RecordError(code, {"kind": kind, "reason": exc.reason}) from exc


class RecordSink:
    def __init__(
        self,
        recorder: SessionRecorder,
        unit: UnitRef,
        session: int,
        sub: str | None,
        provider: str | None,
        exact: Sequence[str] = (),
    ) -> None:
        self.recorder = recorder
        self.patterns = replace(recorder.patterns, exact=tuple(v for v in exact if len(v) >= 8))
        self.batch = EntryBatch(recorder.port, unit, session, sub, recorder.log, MAX_OPS, MAX_BYTES)
        self.provider = provider
        self.open_data: dict[str, tuple[bool, Mapping[str, JsonValue], Trust]] = {}

    def _address(self, session: int) -> str:
        unit = self.batch.unit
        path = f"{unit.address}/attempt:{unit.attempt}/session:{session}"
        return path + "/" + self.batch.sub if self.batch.sub else path

    def _payload(
        self,
        kind: str,
        phase: Phase,
        facts: Mapping[str, JsonValue],
        body: Content | StoredBody | None,
        filled_in: bool,
        opened: Mapping[str, JsonValue] | None = None,
    ) -> dict[str, JsonValue]:
        facts = dict(facts)
        if (
            kind == "fault"
            and phase == "open"
            and "fingerprint" not in facts
            and isinstance(facts.get("kind"), str)
        ):
            facts["fingerprint"] = fault_fingerprint(
                cast(str, facts["kind"]),
                cast(str | None, facts.get("code")),
                cast(str | None, facts.get("reason")),
            )
        try:
            check_payload(kind, phase, facts, body, filled_in, open_facts=opened)
        except EntryShapeError as exc:
            raise RecordError(
                "PAYLOAD_INVALID", {"kind": kind, "phase": phase, "reason": exc.reason}
            ) from exc
        return redact_facts(kind, facts, self.patterns)

    async def _body(self, key: str, body: Content | StoredBody | None, trust: Trust) -> JsonValue:
        if body is None:
            return None
        if isinstance(body, StoredBody):
            return {
                "hash": body.hash,
                "size": body.size,
                "media_type": body.media_type,
                "inline": None,
                "excerpt": None,
                "not_kept": False,
            }
        if len(body.media_type) > 255 or not MEDIA_TYPE.fullmatch(body.media_type.lower()):
            raise RecordError("PAYLOAD_INVALID", {"reason": "media_type"})
        prepared = decide_body(body, self.patterns)
        lost = False
        inline = None
        if prepared.inline:
            inline = base64.b64encode(prepared.stored).decode("ascii")
        else:
            try:
                await self.recorder.custody.put(
                    self.batch.scope.tenant,
                    prepared.stored,
                    prepared.media_type,
                    outside=trust == "outside",
                )
            except (StoreUnavailable, BlobTooLarge) as exc:
                self.recorder.log.warning(
                    "session body not kept key=%s hash=%s size=%d error=%s",
                    key,
                    prepared.hash,
                    prepared.size,
                    type(exc).__name__,
                )
                lost = True
            except RecordError as exc:
                self.batch.fail(exc)
                raise
        return {
            "hash": prepared.hash,
            "size": prepared.size,
            "media_type": prepared.media_type,
            "inline": inline,
            "excerpt": prepared.excerpt,
            "not_kept": lost,
        }

    def _open(
        self,
        kind: str,
        key: str,
        facts: Mapping[str, JsonValue],
        body: Content | StoredBody | None,
        time: datetime | None,
        actor: EntryActor | None,
        uses: Sequence[CatalogUse],
        after_point: EntryKey | None,
        cause: EntryCause | None,
        trust: Trust,
        level: Level | None,
        level_note: str | None,
        terms: Terms | None,
        filled_in: bool,
    ) -> Operation:
        spec = ENTRY_KINDS[kind]
        actor = actor or EntryActor(spec.actor, None)
        if actor.kind == "provider":
            if self.provider is None:
                raise RecordError("PAYLOAD_INVALID", {"reason": "provider_unknown"})
            actor = EntryActor(actor.kind, actor.ref or self.provider)
        prepared = self._payload(kind, "open", facts, body, filled_in)
        return {
            "op": "open",
            "kind": kind,
            "key": key,
            "version": spec.version,
            "time": (time or self.recorder.clock()).isoformat(),
            "actor": {"kind": actor.kind, "ref": actor.ref},
            "facts": prepared,
            "body": None,
            "uses": [{"ref": u.ref, "hash": u.hash} for u in uses],
            "after_point": _key("point", after_point) if after_point is not None else None,
            "cause": {
                "kind": cause.kind,
                "id": _key(*cause.entry) if cause.entry is not None else cause.id,
            }
            if cause is not None
            else None,
            "trust": trust,
            "level": level,
            "level_note": level_note,
            "terms": terms,
            "filled_in": filled_in,
            "data_class": None,
        }

    def _close(
        self,
        kind: str,
        key: str,
        facts: Mapping[str, JsonValue],
        body: Content | StoredBody | None,
        trust: Trust | None,
        terms: Terms | None,
        filled_in: bool,
        opened: Mapping[str, JsonValue],
    ) -> Operation:
        return {
            "op": "close",
            "key": key,
            "kind": kind,
            "facts": self._payload(kind, "close", facts, body, filled_in, opened),
            "body": None,
            "trust": "outside" if trust == "outside" else None,
            "terms": terms,
        }

    async def open(
        self,
        kind: str,
        key: EntryKey,
        *,
        facts: Mapping[str, JsonValue] = {},
        body: Content | StoredBody | None = None,
        time: datetime | None = None,
        actor: EntryActor | None = None,
        uses: Sequence[CatalogUse] = (),
        after_point: EntryKey | None = None,
        cause: EntryCause | None = None,
        trust: Trust = "inside",
        level: Level | None = None,
        level_note: str | None = None,
        terms: Terms | None = None,
        filled_in: bool = False,
    ) -> None:
        self.batch.check()
        text = _key(kind, key)
        op = self._open(
            kind,
            text,
            facts,
            body,
            time,
            actor,
            uses,
            after_point,
            cause,
            trust,
            level,
            level_note,
            terms,
            filled_in,
        )
        op["body"] = await self._body(text, body, trust)
        await self.batch.gather([op])
        self.open_data[text] = (filled_in, facts, trust)

    async def close(
        self,
        kind: str,
        key: EntryKey,
        *,
        facts: Mapping[str, JsonValue] = {},
        body: Content | StoredBody | None = None,
        trust: Trust | None = None,
        terms: Terms | None = None,
    ) -> None:
        self.batch.check()
        text = _key(kind, key)
        filled_in, opened, original_trust = self.open_data.get(text, (False, {}, "inside"))
        op = self._close(kind, text, facts, body, trust, terms, filled_in, opened)
        body_trust = "outside" if trust == "outside" else original_trust
        op["body"] = await self._body(text, body, body_trust)
        await self.batch.gather([op])

    async def open_and_close(
        self,
        kind: str,
        key: EntryKey,
        *,
        facts: Mapping[str, JsonValue] = {},
        body: Content | StoredBody | None = None,
        time: datetime | None = None,
        actor: EntryActor | None = None,
        uses: Sequence[CatalogUse] = (),
        after_point: EntryKey | None = None,
        cause: EntryCause | None = None,
        trust: Trust = "inside",
        level: Level | None = None,
        level_note: str | None = None,
        terms: Terms | None = None,
        filled_in: bool = False,
    ) -> None:
        self.batch.check()
        text = _key(kind, key)
        spec = ENTRY_KINDS[kind]
        close_names = {f.name for f in spec.facts if f.phase == "close"}
        opened = {k: v for k, v in facts.items() if k not in close_names}
        closed = {k: v for k, v in facts.items() if k in close_names}
        op = self._open(
            kind,
            text,
            opened,
            body if spec.body_open != "none" else None,
            time,
            actor,
            uses,
            after_point,
            cause,
            trust,
            level,
            level_note,
            terms,
            filled_in,
        )
        end = self._close(
            kind,
            text,
            closed,
            body if spec.body_open == "none" else None,
            None,
            None,
            filled_in,
            opened,
        )
        body_op = op if spec.body_open != "none" else end
        body_op["body"] = await self._body(text, body, trust)
        ops = [op, end]
        if kind == "session_ended":
            ops.insert(
                0,
                {
                    "op": "abandon_open",
                    "reason": "stopped"
                    if facts.get("settlement") == "stopped"
                    else "session_failed",
                },
            )
        await self.batch.gather(ops)
        self.open_data[text] = (filled_in, opened, trust)

    async def abandon(self, kind: str, key: EntryKey, reason: AbandonReason) -> None:
        self.batch.check()
        await self.batch.gather(
            [{"op": "abandon", "kind": kind, "key": _key(kind, key), "reason": reason}]
        )

    async def abandon_open(self, reason: AbandonReason = "worker_lost") -> None:
        await self.batch.gather([{"op": "abandon_open", "reason": reason}])

    async def flush(self) -> AppendResult | None:
        return await self.batch.flush()

    async def entry(self, kind: str, key: EntryKey) -> EntryRow | None:
        rows = await self.entries(kind, [key])
        return rows.get(_key(kind, key))

    async def entries(self, kind: str, keys: Sequence[EntryKey]) -> Mapping[str, EntryRow]:
        await self.batch.drain()
        rows = await self.recorder.port.entries_by_key(
            self.batch.scope,
            RunId(self.batch.unit.run_id),
            self._address(self.batch.session),
            [_key(kind, k) for k in keys],
        )
        for row in rows:
            self.batch.reopened[row.key] = row.reopened
            self.open_data[row.key] = (row.filled_in, row.facts, row.trust)
        return {row.key: row for row in rows}

    async def newest_fault(self, session: int) -> Literal["declined", "cut_short"] | None:
        await self.batch.drain()
        row = await self.recorder.port.newest_fault(
            self.batch.scope,
            RunId(self.batch.unit.run_id),
            self._address(session),
            ["declined", "cut_short"],
        )
        return (
            cast(Literal["declined", "cut_short"], row.facts["kind"]) if row is not None else None
        )
