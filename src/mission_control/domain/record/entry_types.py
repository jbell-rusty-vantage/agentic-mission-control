"""Declared fields of a session record entry (07 §7.1 and §7.3)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from mission_control.domain.engine.canonical_json import Hash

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
BodyForm = Literal["none", "content", "stored"]
CloseBody = Literal["none", "content", "stored", "content_or_stored"]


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
