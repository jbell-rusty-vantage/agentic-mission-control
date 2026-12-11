"""Define the record feed and grant messages shared by the run and access domains."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from mission_control.domain.json_value import JsonValue


@dataclass(frozen=True)
class FeedRequest:
    run_id: UUID
    prefix: str = ""
    cursor: UUID | None = None
    limit: int = 50


@dataclass(frozen=True)
class RecordGrantRequest:
    run_id: UUID
    reader: UUID
    prefix: str
    enabled: bool
    purpose: Literal["live", "archive"] = "live"


@dataclass(frozen=True)
class RecordReply:
    receipt: Mapping[str, JsonValue]
