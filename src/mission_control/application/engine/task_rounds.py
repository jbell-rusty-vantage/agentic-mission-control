"""Define the request and reply types for reading and resolving checkpoint rounds."""

from collections.abc import Mapping
from dataclasses import dataclass
from uuid import UUID

from mission_control.domain.json_value import JsonValue


@dataclass(frozen=True)
class PacketRequest:
    run_id: UUID
    address: str
    round: int


@dataclass(frozen=True)
class PacketReply:
    packet: Mapping[str, JsonValue]
    packet_hash: str


@dataclass(frozen=True)
class ReviewDecision:
    kind: str
    task: str
    round: int
    packet_hash: str
    decision_id: str
    purpose: str
    result_hash: str
    action: str
    payload: Mapping[str, JsonValue]


@dataclass(frozen=True)
class ReviewReply:
    receipt: Mapping[str, JsonValue]
