"""The six provider facets and their work-process values (06, 7.1)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, Never, Protocol

from mission_control.domain.context.composition_stand_in import Composition as Composition
from mission_control.domain.engine.canonical_json import Hash
from mission_control.domain.engine.compiler.findings import Refusal
from mission_control.domain.engine.sealed_plan import SealedPlan
from mission_control.domain.json_value import JsonValue
from mission_control.domain.sandbox.sandbox_rules import SandboxRef as SandboxRef
from mission_control.domain.sandbox.sandbox_rules import SnapshotRef as SnapshotRef
from mission_control.domain.search.provider_table import SessionClass as SessionClass

if TYPE_CHECKING:
    from mission_control.application.record.session_recorder import RecordSink as RecordSink
    from mission_control.domain.agents.agent_configuration import (
        WorkerConfiguration as WorkerConfiguration,
    )
    from mission_control.domain.engine.session_wire import DriveKind, SessionEnd
    from mission_control.domain.engine.unit_wire import UnitRef
    from mission_control.domain.record.entry_types import CatalogUse, EntryKey, EntryRow

# Later contracts supply inhabitants for these capabilities. Step two has none.
type Receipt = Never
type ProviderRequest = str | Mapping[str, JsonValue]


LadderStep = Literal["clear", "compact"]
PointKind = Literal["turn_end", "tool_end", "subagent_end", "provider_checkpoint"]


@dataclass(frozen=True)
class ProviderPin:
    provider: str
    version: str


@dataclass(frozen=True)
class PlacedItem:
    part: str

    where: str

    hash: Hash


@dataclass(frozen=True)
class SessionRef:
    unit: UnitRef
    session: int
    handle: Mapping[str, JsonValue]


@dataclass(frozen=True)
class SessionSpec:
    pin: ProviderPin
    unit: UnitRef
    session: int
    ref: SessionRef
    configuration_hash: Hash
    instruction_hash: Hash
    tools_hash: Hash
    composition_hash: Hash
    window_trigger: int | None
    offload_size: int | None
    budget_signal: int | None
    placements: tuple[PlacedItem, ...]
    native: object


@dataclass(frozen=True)
class Delivery:
    document: Hash
    size: int
    items: int
    receipts: tuple[Receipt, ...]


@dataclass(frozen=True)
class PointHandle:
    kind: PointKind
    handle: Mapping[str, JsonValue]
    snapshot: Hash | None


@dataclass(frozen=True)
class CollectedOutput:
    path: str
    hash: Hash
    size: int
    media_type: str


@dataclass(frozen=True)
class DriveResult:
    kind: DriveKind
    end: SessionEnd | None
    point: PointHandle | None
    wait_id: str | None


@dataclass(frozen=True)
class TokenCount:
    tokens: int
    counter: str


@dataclass(frozen=True)
class KeepResult:
    step: LadderStep
    before: Mapping[str, int]
    after: Mapping[str, int]
    point: PointHandle | None


class TranscriptPages(Protocol):
    def page(self, offset: int) -> str: ...


class DriveContext(Protocol):
    repair: tuple[str, ...]
    repair_number: int
    delivery: Hash | None
    release: Mapping[str, JsonValue] | None
    segment_s: int
    driver: tuple[int, int]

    record: RecordSink

    mailbox: Mailbox
    budget: BudgetAccount
    broker: SubagentRequests | None
    keeper: WindowKeeper
    outputs: SubmitDesk

    def beat(self, point: PointHandle | None) -> None: ...
    def cancelled(self) -> bool: ...
    async def entries(self, kind: str, keys: Sequence[EntryKey]) -> Mapping[str, EntryRow]: ...


class ProviderPort(Protocol):
    pin: ProviderPin

    async def materialize(
        self,
        cfg: WorkerConfiguration,
        comp: Composition,
        sandbox: SandboxRef | None,
        unit: UnitRef,
        session: int,
        *,
        keys: Mapping[str, str] | None = None,
    ) -> SessionSpec: ...

    async def deliver(self, spec: SessionSpec, plan: SealedPlan) -> Delivery: ...
    async def collect(self, session: SessionRef) -> tuple[CollectedOutput, ...]: ...

    async def workspace_snapshot(
        self, session: SessionRef, *, pin_session: bool = False
    ) -> tuple[Hash, int]: ...

    async def drive(
        self, session: SessionRef, spec: SessionSpec, ctx: DriveContext
    ) -> DriveResult: ...

    def assemble(self, cfg: WorkerConfiguration, comp: Composition) -> ProviderRequest: ...
    async def count(self, request: ProviderRequest) -> TokenCount: ...
    async def keep(
        self, session: SessionRef, spec: SessionSpec, step: LadderStep, block: KeepBlock
    ) -> KeepResult: ...

    async def snapshot(self, session: SessionRef) -> SnapshotRef: ...
    async def restore(self, spec: SessionSpec, snap: SnapshotRef) -> None: ...

    async def resume_at(
        self, spec: SessionSpec, point: PointHandle, *, fork: bool
    ) -> SessionRef: ...
    async def history_gap(self, session: SessionRef, record: RecordSink) -> tuple[str, ...]: ...

    async def copy_session(self, source: SessionRef, target: SessionRef) -> None: ...


@dataclass(frozen=True)
class BoundaryAddition:
    sender: str
    text: str
    digest: str
    files: tuple[tuple[str, str], ...]
    received: str
    sender_kind: Literal["agent", "person"]
    kind: str


@dataclass(frozen=True)
class BoundaryState:
    run: Literal["active", "paused", "gone"]
    additions: tuple[BoundaryAddition, ...]


class Mailbox(Protocol):
    async def at_boundary(self, boundary: str, known: list[str]) -> BoundaryState: ...


class BudgetAccount(Protocol):
    async def settle(self, model_call: EntryKey, usage: Mapping[str, int]) -> str | None: ...


@dataclass(frozen=True)
class KeepBlock:
    text: str


@dataclass(frozen=True)
class KeeperAsk:
    step: Literal["clear", "compact", "relay"]
    block: KeepBlock | None


class WindowKeeper(Protocol):
    def observe(
        self, first: bool, count: int, owed: Sequence[str], checklist: JsonValue
    ) -> None: ...

    async def after_call(self, usage: Mapping[str, int]) -> KeeperAsk | None: ...

    async def cut(self, messages: Sequence[Mapping[str, JsonValue]]) -> str | None: ...


@dataclass(frozen=True)
class SubmitAnswer:
    outcome: Literal["recorded", "refused"]
    facts: Mapping[str, JsonValue]
    refusals: tuple[Refusal, ...]
    checks: tuple[Mapping[str, JsonValue], ...] = ()


class SubmitDesk(Protocol):
    async def resolve_receipt(
        self, source: str, revision: int, target: str
    ) -> Mapping[str, JsonValue] | None: ...

    async def submit(
        self,
        call_id: str,
        output: str,
        hash: Hash,  # noqa: A002 -- 06 defines this keyword.
        size: int,
        stated: Mapping[str, JsonValue],
        data: bytes,
        *,
        verified_form: str | None = None,
    ) -> SubmitAnswer: ...
    def owed(self) -> tuple[str, ...]: ...


class SubagentRequests(Protocol):
    def tool_slot(self, waiting: bool) -> AbstractAsyncContextManager[None]: ...

    def scope(self, name: str, cfg: WorkerConfiguration) -> DriveContext: ...

    async def invoke(self, actor: str, call: str, verb: str, args: Mapping[str, Any]) -> Any: ...


class ReleaseRead(Protocol):
    async def release_of(self, unit: UnitRef, wait_id: str) -> str | None: ...

    async def decision(self, unit: UnitRef, release_id: str) -> Mapping[str, JsonValue]: ...


class ProviderRefused(Exception):
    def __init__(self, code: str, reason: str = "", *, uses: tuple[CatalogUse, ...] = ()) -> None:
        self.uses = uses
        self.code = code
        self.reason = reason
        super().__init__(code, reason)


class TurnUncertain(Exception):
    def __init__(self, point: PointHandle | None) -> None:
        self.point = point
        super().__init__(point)
