"""Declared fields of a session record entry (07 §7.1 and §7.3)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

from mission_control.domain.engine.canonical_json import Hash
from mission_control.domain.json_value import JsonValue

EntryKey = tuple[str | int, ...]
Phase = Literal["open", "close"]
Family = Literal[
    "talk", "model", "tools", "delegation", "people", "context", "results", "lifecycle", "artifacts"
]
ActorKind = Literal["agent", "person", "engine", "hook", "provider"]
FactType = Literal[
    "string",
    "integer",
    "number",
    "boolean",
    "hash",
    "object",
    "array",
    "string_or_null",
    "integer_or_null",
    "number_or_null",
    "hash_or_null",
]
BodyForm = Literal["none", "content", "stored", "optional_stored"]
CloseBody = Literal["none", "content", "stored", "content_or_stored", "optional_stored"]


@dataclass(frozen=True)
class Content:
    data: bytes
    media_type: str


@dataclass(frozen=True)
class StoredBody:
    hash: Hash
    size: int
    media_type: str


@dataclass(frozen=True)
class FactSpec:
    name: str
    type: FactType
    phase: Phase
    required: bool
    exact: bool
    optional: bool = False


@dataclass(frozen=True)
class KindSpec:
    kind: str
    family: Family
    version: int
    key_family: str
    built: bool
    owner: str
    key_parts: tuple[tuple[str, ...], ...]
    facts: tuple[FactSpec, ...]
    body_open: BodyForm
    body_close: CloseBody
    actor: ActorKind


class EntryShapeError(ValueError):
    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


EntryState = Literal["open", "closed", "abandoned"]
Trust = Literal["inside", "outside"]
Terms = Literal["cite", "display_only"]
Level = Literal["native", "emulated", "absent"]


AbandonReason = Literal["worker_lost", "interrupted", "session_failed", "stopped", "superseded"]
OpOutcome = Literal["inserted", "reopened", "closed", "abandoned", "repeat", "stale"]
BlobState = Literal["present", "expired", "deleted", "lost"]
BodyState = Literal["present", "expired", "deleted", "lost", "not_kept"]


@dataclass(frozen=True)
class EntryActor:
    kind: ActorKind
    ref: str | None


@dataclass(frozen=True)
class CatalogUse:
    ref: str
    hash: Hash


@dataclass(frozen=True)
class EntryCause:
    kind: Literal["entry", "command", "event"]
    entry: tuple[str, EntryKey] | None = None
    id: str | None = None


@dataclass(frozen=True)
class EntryBody:
    hash: Hash
    size: int
    media_type: str
    inline: bytes | None
    excerpt: str | None
    not_kept: bool


@dataclass(frozen=True)
class BodyPointer:
    hash: Hash
    size: int
    media_type: str
    state: BodyState


@dataclass(frozen=True)
class EntryRow:
    key: str
    kind: str
    kind_version: int
    address: str
    seq: int
    position: int
    state: EntryState
    time: datetime
    actor: EntryActor
    facts: Mapping[str, JsonValue]
    body: BodyPointer | None
    inline: bytes | None
    excerpt: str | None
    uses: tuple[CatalogUse, ...]
    after_point: str | None
    cause: Mapping[str, JsonValue] | None
    trust: Trust
    data_class: str | None
    level: Level | None
    level_note: str | None
    terms: Terms | None
    filled_in: bool
    reopened: int
    abandoned_reason: AbandonReason | None
    recorded_at: datetime


@dataclass(frozen=True)
class OpResult:
    index: int
    key: str | None
    outcome: OpOutcome
    differs: bool


@dataclass(frozen=True)
class AppendedEntry:
    key: str
    seq: int
    position: int
    state: EntryState
    reopened: int


@dataclass(frozen=True)
class AppendResult:
    batch_id: UUID
    ops: tuple[OpResult, ...]
    entries: tuple[AppendedEntry, ...]
    abandoned: int


class RecordError(ValueError):
    def __init__(self, code: str, detail: Mapping[str, JsonValue]) -> None:
        self.code = code
        self.detail = detail
        super().__init__(code)
