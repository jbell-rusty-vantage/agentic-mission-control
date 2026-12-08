"""Ordered scheduler decisions and the projection used to seal transfer plans (05 §7.2)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

from mission_control.domain.engine.canonical_json import Hash
from mission_control.domain.engine.compiler.compile_types import Address
from mission_control.domain.engine.expressions import FactName

from .state import (
    AcceptedHeadView,
    CancelReason,
    DecideCause,
    EdgeOutcome,
    FactValue,
    QueueClass,
    ReleaseResult,
    RouteForm,
    RunResult,
    SavedOutput,
    SkipReason,
    UnitStatus,
    UnitView,
    WaitReason,
)


@dataclass(frozen=True)
class NewUnit:  # a unit a decision creates
    address: Address
    stage: Address
    kind: str
    parent: Address  # "" for a stage of the root graph
    item: Mapping[str, object] | None = field(
        default=None, metadata={"canonical_default": True, "omit_default": True}
    )
    scope: Address | None = field(
        default=None, metadata={"canonical_default": True, "omit_default": True}
    )
    configuration_hash: Hash | None = field(
        default=None, metadata={"canonical_default": True, "omit_default": True}
    )
    product_hash: Hash | None = field(
        default=None, metadata={"canonical_default": True, "omit_default": True}
    )


@dataclass(frozen=True)
class EdgeDecision:
    consumer: Address
    form: RouteForm
    outcome: EdgeOutcome


@dataclass(frozen=True)
class Decide:  # a unit's status, held flag or wait reason, decided
    address: Address
    attempt: int  # the attempt the decision is about: a settlement's or condition's own attempt
    cause: DecideCause  # what decided it: a settlement, a condition, Activation, a cancel, a wait
    status: UnitStatus
    held: bool
    wait_reason: WaitReason | None
    wait_detail: str | None
    release_result: (
        ReleaseResult | None
    )  # set when Activation decided it ("release", "wait", "closed")
    reason: CancelReason | None
    reason_detail: Address | None
    accepted: tuple[
        SavedOutput, ...
    ]  # cause "settlement" and status "accepted": the outputs accepted
    facts: Mapping[FactName, FactValue]  # the same: the declared facts the accepted outputs carry
    settlement_hash: Hash | None  # cause "settlement": the result hash decided
    condition_index: int | None  # cause "condition": the index of the condition decided
    settles: bool = False  # cause "cancel": the decision also settles the attempt `stopped`
    # (ruling B-11)
    kind: Literal["decide"] = "decide"
    witness: Mapping[str, object] | None = field(
        default=None, metadata={"canonical_default": True, "omit_default": True}
    )


@dataclass(frozen=True)
class Skip:
    address: Address
    reason: SkipReason
    kind: Literal["skip"] = "skip"


@dataclass(frozen=True)
class Route:
    upstream: Address  # the unit whose outcome the routes decide
    outcomes: tuple[EdgeDecision, ...]  # in consumer, then form, order; never empty
    kind: Literal["route"] = "route"


@dataclass(frozen=True)
class Iterate:  # framed (12): a loop's next iteration; scheduler@1 never returns one
    container: Address
    iteration: int
    units: tuple[NewUnit, ...]
    kind: Literal["iterate"] = "iterate"
    expansion: Mapping[str, object] = field(
        default_factory=dict, metadata={"canonical_default": True, "omit_default": True}
    )


@dataclass(frozen=True)
class Expand:  # framed (12): a map's items, or its scopes; scheduler@1 never returns one
    container: Address
    units: tuple[NewUnit, ...]
    scopes: tuple[Address, ...]
    kind: Literal["expand"] = "expand"
    expansion: Mapping[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class Invalidate:  # framed (15): a go back's invalidation set; scheduler@1 never returns one
    addresses: tuple[Address, ...]
    cycle: int
    units: tuple[NewUnit, ...]
    kind: Literal["invalidate"] = "invalidate"


@dataclass(frozen=True)
class Admit:
    address: Address
    attempt: int  # the unit's attempt + 1: 1 at the first admission
    repair_turns: int  # the stage's `attempts`
    queue_class: QueueClass
    kind: Literal["admit"] = "admit"


@dataclass(frozen=True)
class Complete:
    result: RunResult
    accepted: bool  # stand-in of 13's run result (`judge_run_accepted`, A9)
    cause: Literal["closed", "fail_fast", "holds_expired", "stop"]
    kind: Literal["complete"] = "complete"
    reviewed_exports: Mapping[str, object] | None = field(
        default=None, metadata={"canonical_default": True, "omit_default": True}
    )


Decision = Decide | Skip | Route | Iterate | Expand | Invalidate | Admit | Complete


@dataclass(frozen=True)
class DecidedView:  # the scope after this step's decisions (rulings B-1, B-2)
    units: Mapping[Address, UnitView]  # with every decision applied
    edge_outcomes: Mapping[
        tuple[Address, Address, RouteForm], EdgeOutcome
    ]  # stored, plus this step's routes
    accepted_heads: Mapping[tuple[Address, str], AcceptedHeadView]  # stored, plus this step's


@dataclass(frozen=True)
class Step:
    decisions: tuple[Decision, ...]  # in the order the five parts made them (A2)
    next_wake: datetime | None  # the earliest timer, or None
    end: RunResult | None  # set when a `Complete` is among the decisions
    more: bool  # true when part 4 stopped at the admission batch or the row size
    view: DecidedView  # what the tick seals transfer plans from; never sent to the database
