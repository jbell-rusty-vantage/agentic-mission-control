"""Bounded run snapshots, ordered changes and person-selected record subtrees."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from mission_control.application.ports.blob_custody_port import BlobScope
from mission_control.application.ports.session_recorder_port import SessionRecorderPort
from mission_control.domain.json_value import JsonValue
from mission_control.domain.record.entry_address import parse_read_address
from mission_control.domain.surface.edge_types import CallContext, OperationEntry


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


def record_operations(rows: SessionRecorderPort) -> tuple[OperationEntry, ...]:
    async def feed(call: CallContext, request: FeedRequest) -> RecordReply:
        prefix = parse_read_address(request.prefix)
        if prefix is None or prefix.entry is not None or not 1 <= request.limit <= 100:
            return RecordReply({"state": "invalid"})
        result = await rows.run_feed(
            BlobScope(call.tenant, call.application),
            request.run_id,
            call.actor_chain[-1].principal,
            request.prefix,
            request.cursor,
            request.limit,
        )
        return RecordReply(result)

    async def grant(call: CallContext, request: RecordGrantRequest) -> RecordReply:
        prefix = parse_read_address(request.prefix)
        if prefix is None or prefix.entry is not None:
            return RecordReply({"state": "invalid"})
        actor = call.actor_chain[-1]
        if len(call.actor_chain) != 1 or actor.kind != "person" or actor.principal != call.subject:
            return RecordReply({"state": "unavailable"})
        result = await rows.set_record_grant(
            BlobScope(call.tenant, call.application),
            request.run_id,
            actor.principal,
            request.reader,
            request.prefix,
            request.enabled,
            request.purpose,
        )
        return RecordReply(result)

    return (
        OperationEntry(
            name="read_run_feed",
            mode="read",
            principals=frozenset({"agent", "person"}),
            person_only=False,
            features=("mc.observe-explain",),
            owner="Session recorder",
            group="launch_and_watch",
            request=FeedRequest,
            reply=RecordReply,
            summary="Read a scoped snapshot or resume ordered changes from its cursor.",
            surfaces=frozenset({"api", "mcp", "cli", "socketio"}),
            document_field=None,
            handler=feed,
        ),
        OperationEntry(
            name="set_record_grant",
            mode="act",
            principals=frozenset({"person"}),
            person_only=True,
            features=("mc.observe-explain",),
            owner="Session recorder",
            group=None,
            request=RecordGrantRequest,
            reply=RecordReply,
            summary="Grant or revoke a reader's live subtree or finished-run archive.",
            surfaces=frozenset({"api", "cli"}),
            document_field=None,
            handler=grant,
        ),
    )
