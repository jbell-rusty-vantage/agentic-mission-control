"""Define the record feed, normalize selections and digest the authorized projection."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal, cast
from uuid import UUID

from mission_control.domain.engine.canonical_json import hash_canonical
from mission_control.domain.engine.scheduler.map_controller import encode_key
from mission_control.domain.json_value import JsonValue
from mission_control.domain.record.entry_address import parse_read_address
from mission_control.domain.record.run_events import (
    HEADS,
    KINDS,
    POLICY,
    PROJECTION,
    PROTOCOL,
    RETENTION,
    STATUS_KINDS,
    SUBMITTER_KINDS,
    SUBMITTER_POLICY,
)
from mission_control.domain.surface.edge_types import CallContext


@dataclass(frozen=True)
class FeedRequest:
    run_id: UUID
    prefix: str = ""
    cursor: UUID | None = None
    limit: int = 50


@dataclass(frozen=True)
class SubscriptionRequest:
    """Ask for one cut or bounded changes in the reader's run projection."""

    run_id: UUID
    protocol: str
    projection: str = "run/1"
    path: tuple[str, ...] = ()
    depth: int = 1200
    kinds: tuple[str, ...] = ()
    detail: Literal["status", "activity"] = "activity"
    heads: tuple[str, ...] = ()
    start: Literal["current", "history", "resume"] = "current"
    cursor: UUID | None = None
    through: UUID | None = None
    limit: int = 50
    max_bytes: int = 1048576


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


def read_prefix(path: tuple[str, ...]) -> str | None:
    """Encode a decoded structural path, keeping slashes in map keys inside their segment.

    Args:
        path: Ordered unit and session segments. The empty path means the entire run.
    """
    parts: list[str] = []
    for segment in path:
        if not segment or not segment.isprintable():
            return None
        if segment.startswith("item:"):
            if not segment[5:]:
                return None
            segment = "item:" + encode_key(segment[5:])
        elif "/" in segment or "%" in segment:
            return None
        parts.append(segment)
    prefix = "/".join(parts)
    address = parse_read_address(prefix)
    return prefix if address is not None and address.entry is None else None


def selection(call: CallContext, request: SubscriptionRequest) -> dict[str, JsonValue] | None:
    """Bind the audience and filters without pinning the network's page size.

    Args:
        call: Verified subject and acting principal.
        request: Bounded wire selection, parsed at the operation edge.
    """
    if request.protocol != PROTOCOL or request.projection != PROJECTION:
        return None
    if (request.start == "resume") != (request.cursor is not None):
        return None
    if request.start == "current" and request.through is not None:
        return None
    kinds = KINDS if request.detail == "activity" else STATUS_KINDS
    submitting = call.actor_chain[-1].kind == "agent"
    if submitting:
        if not call.authority_reader.is_scoped or request.detail != "status":
            return None
        kinds = SUBMITTER_KINDS
    if not kinds.issuperset(request.kinds) or not set(HEADS).issuperset(request.heads):
        return None
    # Replaying opens alone cannot reconstruct the currently open set at the snapshot.
    if "entry.opened" in request.kinds and "entry.closed" not in request.kinds:
        return None
    if any(len(values) != len(set(values)) for values in (request.kinds, request.heads)):
        return None
    return {
        "application": call.application,
        "subject": str(call.subject),
        "actors": [str(actor.principal) for actor in call.actor_chain],
        "protocol": PROTOCOL,
        "projection": PROJECTION,
        "policy": SUBMITTER_POLICY if submitting else POLICY,
        "retention": RETENTION,
        "depth": request.depth,
        "detail": request.detail,
        "kinds": list[JsonValue](sorted(request.kinds or kinds)),
        "heads": list[JsonValue](sorted(request.heads or HEADS)),
    }


def describe_page(
    page: Mapping[str, JsonValue], request: SubscriptionRequest, *, submitter: bool = False
) -> dict[str, JsonValue]:
    """Attach a digest to each fact, independent of batching, generation or visible offsets.

    Args:
        page: Database projection for the authorized audience.
        request: Current display binding.
        submitter: Enforce the narrower agent projection at the response boundary.
    """
    result: dict[str, JsonValue] = {"protocol": PROTOCOL, "projection": PROJECTION, **page}
    if page["state"] not in ("snapshot", "changes"):
        return result
    result["run_id"] = str(request.run_id)
    result["heads"] = list[JsonValue](sorted(request.heads or HEADS))
    result["detail"] = request.detail
    items: list[JsonValue] = []
    allowed = KINDS if request.detail == "activity" else STATUS_KINDS
    if submitter:
        allowed = SUBMITTER_KINDS
    if request.kinds:
        allowed = allowed.intersection(request.kinds)
    for row in cast(list[dict[str, JsonValue]], page["items"]):
        if row["kind"] not in allowed:
            return {"state": "gap", "protocol": PROTOCOL, "projection": PROJECTION}
        payload = row["payload"]
        if submitter and (
            not isinstance(payload, dict)
            or payload.keys() != {"address", "attempt"}
            or not isinstance(payload["address"], str)
            or type(payload["attempt"]) is not int
        ):
            return {"state": "gap", "protocol": PROTOCOL, "projection": PROJECTION}
        stable = {key: row[key] for key in ("id", "kind", "at", "payload")}
        items.append({**stable, "seq": row["seq"], "digest": hash_canonical(stable)})
    result["items"] = items
    return result
