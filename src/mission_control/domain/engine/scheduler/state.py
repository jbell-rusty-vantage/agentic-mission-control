"""The immutable snapshot and sealed inputs read by one scheduler tick (05 §7.2)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, NewType
from uuid import UUID

from mission_control.domain.engine.canonical_json import Hash
from mission_control.domain.engine.compiler.compile_types import Address
from mission_control.domain.engine.expressions import Facts
from mission_control.domain.surface.edge_types import JsonValue

RunId = NewType("RunId", UUID)
_ROOT_ADDRESS = Address("")
UnitStatus = Literal[
    "blocked",
    "ready",
    "running",
    "paused",
    "waiting",
    "accepted",
    "rejected",
    "failed",
    "cancelled",
    "skipped",
    "invalidated",
]
WaitReason = Literal[
    "upstream",
    "person",
    "declared_cap",
    "budget",
    "pending_guard",
    "worker_capacity",
    "resolving_sources",
    "stagger",
    "paused",
    "awaiting_decision",
    "not_chosen_line",
]
ReleaseResult = Literal["release", "wait", "skip", "closed"]
EdgeClass = Literal["accepted", "skipped", "closed", "open", "routed"]
SkipReason = Literal["route_not_taken", "when_false", "when_unknown", "input_skipped"]
CancelReason = Literal[
    "stop", "surplus", "upstream_not_accepted", "go_back", "deadline", "fail_fast"
]
SettlementClass = Literal[
    "complete", "incomplete", "declined", "cut_short", "refused", "uncertain", "stopped", "fault"
]
DecisionKind = Literal[
    "decide", "skip", "route", "iterate", "expand", "invalidate", "admit", "complete"
]
RunResult = Literal["completed", "failed", "stopped"]
RunStatus = Literal["pending", "active", "paused", "ended"]
HintKind = Literal[
    "unit_settled", "command_accepted", "lease_released", "operator_done", "interrupt", "wake"
]
QueueClass = Literal["scheduler", "agent", "sandbox", "compute", "effect", "maintenance"]
WokeBy = Literal[
    "start",
    "more",
    "timer",
    "reconcile",
    "unit_settled",
    "command_accepted",
    "lease_released",
    "operator_done",
]

FactValue = bool | int | float | str | tuple[str, ...]
RouteForm = Literal[
    "route", "on_reject", "on_fail"
]  # a route of `routes`, or the `route` form of the two
EdgeOutcome = Literal["taken", "not_taken"]
DecideCause = Literal["settlement", "condition", "release", "closed", "cancel", "wait"]
ConditionKind = Literal["waiting", "paused", "resumed"]


@dataclass(frozen=True)
class SavedOutput:  # one submitted output, as the attempt's saved result holds it
    name: str
    hash: Hash
    size: int  # bytes
    media_type: str | None
    facts: Mapping[
        str, FactValue
    ]  # the output's declared facts by fact name, read at submit (stand-in, 13)
    revision_id: str | None = field(
        default=None, metadata={"omit_default": True, "canonical_default": True}
    )
    revision: int | None = field(
        default=None, metadata={"omit_default": True, "canonical_default": True}
    )


@dataclass(frozen=True)
class UnitView:  # one unit row as `load_state` returns it
    address: Address
    stage: Address  # the GraphStage the unit is of: equal to `address` at step 2
    kind: str
    status: UnitStatus
    held: bool  # a `rejected` or `failed` unit still waits for a person (class open)
    attempt: int  # the current attempt; 0 before the first admission
    wait_reason: WaitReason | None
    wait_detail: str | None  # the named stage, ceiling, queue class or wait id
    release_result: ReleaseResult | None
    reason: SkipReason | CancelReason | None
    reason_detail: Address | None  # the upstream a `cancelled` unit names
    pending: bool  # the current attempt exists and has no settlement
    holds_slot: bool  # kind `agent`, status `running`, `paused` or `waiting`, and `pending`
    start_listed: bool  # the current attempt's start was listed at least once
    session_started: bool  # the current attempt recorded a session
    last_mark_at: (
        datetime | None
    )  # the newest of the attempt's start listing, session start and alive mark
    parent: Address = _ROOT_ADDRESS
    scope: Address = _ROOT_ADDRESS
    configuration_hash: Hash | None = None
    product_hash: Hash | None = None
    expansion: Mapping[str, JsonValue] | None = None
    item: Mapping[str, JsonValue] | None = None
    admitted_at: datetime | None = None
    first_model_call_at: datetime | None = None


@dataclass(frozen=True)
class SettlementView:  # a settlement row not yet decided
    address: Address
    attempt: int
    settlement: SettlementClass
    outputs: tuple[SavedOutput, ...]
    result_hash: Hash


@dataclass(frozen=True)
class ConditionView:  # the newest unit condition not yet decided, one for each attempt at most
    address: Address
    attempt: int
    session: int
    wait_id: str
    condition: ConditionKind
    index: int  # its place in the attempt's list of conditions, from 0


@dataclass(frozen=True)
class AcceptedHeadView:
    address: Address
    output: str
    hash: Hash
    size: int
    media_type: str | None
    revision_id: str | None = field(
        default=None, metadata={"omit_default": True, "canonical_default": True}
    )
    revision: int | None = field(
        default=None, metadata={"omit_default": True, "canonical_default": True}
    )
    assessment: Mapping[str, JsonValue] | None = field(
        default=None, metadata={"omit_default": True, "canonical_default": True}
    )


@dataclass(frozen=True)
class RunState:  # one snapshot (A1 step 5); the step reads nothing else of the database
    run_id: RunId
    prefix: Address
    run_status: RunStatus
    run_result: RunResult | None  # set when run_status is "ended"
    position: int  # the scope's head: the position the state was loaded at
    units: Mapping[Address, UnitView]  # the scope's units
    facts: Facts  # accepted units' declared facts
    edge_outcomes: Mapping[
        tuple[Address, Address, RouteForm], EdgeOutcome
    ]  # (upstream, consumer, form)
    accepted_heads: Mapping[tuple[Address, str], AcceptedHeadView]  # (unit, output)
    settlements: tuple[SettlementView, ...]  # in address, then attempt, order
    conditions: tuple[ConditionView, ...]  # in address, then attempt, order
    commands: tuple[Mapping[str, JsonValue], ...]  # accepted commands: always empty at step 2 (15)
    timers: tuple[Mapping[str, JsonValue], ...]  # due timers: always empty at step 2 (14, 12)
    scoped_facts: Mapping[Address, Mapping[str, FactValue]] = field(default_factory=dict)
    allocated_slots: int | None = None


@dataclass(frozen=True)
class SealedValues:  # the effective run configuration's engine values (read `run_sealed_values`)
    scheduler: str  # "scheduler@1" at step 2
    scope_width: int  # 200, a starting value sealed with the configuration
    silence_bound_s: int  # 180
    reconcile_interval_s: int  # 300
    admission_batch: int  # 100
    fairness: Literal["by_address"]
    graph_hash: Hash


@dataclass(frozen=True)
class TickInputs:
    now: datetime  # read once by the tick (A1 step 2); the step reads no clock
    woke: tuple[WokeBy, ...]
    free_slots: Mapping[
        QueueClass, int
    ]  # from `read_capacity`: the free slots of fresh rows, by queue class
    sealed: SealedValues
    available_inputs: frozenset[str] | None = None
    expansions: Mapping[Address, object] = field(default_factory=dict)
