"""Session activity payloads and deterministic settlement rules."""

from dataclasses import dataclass
from typing import Literal

from mission_control.domain.engine.unit_wire import Hash, SettlementClass, UnitRef, UnitStart

ResumeClass = Literal[
    "not_started", "at_point", "mid_turn", "waiting", "ended", "ended_unobserved", "uncertain"
]
DriveKind = Literal["ended", "interrupted", "segment", "relay", "paused", "waiting"]
SessionEnd = Literal["complete", "declined", "cut_short"]


@dataclass(frozen=True)
class SessionState:
    unit: UnitRef
    session: int
    provider: str | None
    pin: str | None
    configuration_hash: Hash
    instruction_hash: Hash | None
    tools_hash: Hash | None
    composition_hash: Hash
    session_ref: str | None
    delivery: Hash | None
    wait_id: str | None
    release_id: str | None
    owed: tuple[str, ...]
    stop: bool


@dataclass(frozen=True)
class DriveOutcome:
    kind: DriveKind
    end: SessionEnd | None
    state: SessionState


@dataclass(frozen=True)
class SessionClose:
    state: SessionState
    settlement: SettlementClass


@dataclass(frozen=True)
class UnitCarry:
    state: SessionState
    repairs: int
    drives: int


@dataclass(frozen=True)
class ChildExchange:
    """One exchange with a child agent of a session: the payload of the child exchange workflow
    and its activity. Here, not beside the child broker, because a workflow may import the domain
    and never the application (`imports.workflow`)."""

    unit: UnitRef
    session: int
    name: str
    number: int


def opening_state(u: UnitStart) -> SessionState:
    return SessionState(
        unit=u.unit,
        session=1,
        provider=None,
        pin=None,
        configuration_hash=Hash(u.configuration_hash),
        instruction_hash=None,
        tools_hash=None,
        composition_hash=Hash(u.plan_hash),
        session_ref=None,
        delivery=None,
        wait_id=None,
        release_id=None,
        owed=(),
        stop=False,
    )


def settlement(owed: tuple[str, ...], end: SessionEnd) -> SettlementClass:
    if not owed:
        return "complete"
    return "incomplete" if end == "complete" else end


def settlement_of(error_type: str) -> SettlementClass:
    if error_type == "ProviderRefused":
        return "refused"
    if error_type == "TurnUncertain":
        return "uncertain"
    return "fault"
