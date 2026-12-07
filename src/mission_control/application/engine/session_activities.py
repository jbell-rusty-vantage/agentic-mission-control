"""Prepare, deliver, drive and close a recorded agent session."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from typing import cast

from mission_control.application.engine.session_collaborators import (
    EntrySubmitDesk,
    FixedWindowKeeper,
    GateMailbox,
    NoReleaseRead,
    UnmeteredBudget,
    gate_gone,
)
from mission_control.application.engine.session_definitions import check_session_definitions
from mission_control.application.engine.unit_services import UnitServices
from mission_control.application.ports.provider_port import (
    BudgetAccount,
    Mailbox,
    PointHandle,
    ProviderPort,
    ProviderRefused,
    SessionRef,
    SessionSpec,
    SubagentRequests,
    SubmitDesk,
    TurnUncertain,
    WindowKeeper,
)
from mission_control.application.ports.remote_server_port import RemoteServerProbe
from mission_control.application.ports.run_ledger_port import LedgerRefusal
from mission_control.application.record.blob_custody import BlobCustody, BlobLost
from mission_control.application.record.session_recorder import RecordSink, SessionRecorder
from mission_control.domain.agents.agent_configuration import (
    ConfigInvalid,
    HistoricalStageConfiguration,
    WorkerConfiguration,
    parse_worker_configuration,
)
from mission_control.domain.context.composition_stand_in import compose_step_two
from mission_control.domain.engine.canonical_json import (
    Hash,
    decode_value,
    hash_bytes,
    write_canonical,
)
from mission_control.domain.engine.sealed_plan import SealedPlan
from mission_control.domain.engine.session_wire import (
    DriveOutcome,
    SessionClose,
    SessionState,
    opening_state,
)
from mission_control.domain.engine.unit_wire import UnitStart
from mission_control.domain.json_value import JsonValue
from mission_control.domain.record.entry_types import Content, EntryKey, EntryRow, StoredBody
from mission_control.domain.search.provider_table import ProviderTable
from mission_control.domain.surface.edge_types import TenantId


@dataclass
class SessionDriveContext:
    repair: tuple[str, ...]
    repair_number: int
    delivery: Hash | None
    release: Mapping[str, JsonValue] | None
    segment_s: int
    driver: tuple[int, int]
    record: RecordSink
    mailbox: Mailbox
    budget: BudgetAccount
    keeper: WindowKeeper
    outputs: SubmitDesk
    beat: Callable[[PointHandle | None], None]
    broker: SubagentRequests | None = None
    cancel_requested: bool = False

    def cancelled(self) -> bool:
        return self.cancel_requested

    async def entries(self, kind: str, keys: Sequence[EntryKey]) -> Mapping[str, EntryRow]:
        return await self.record.entries(kind, keys)


class SessionActivities:
    def __init__(
        self,
        providers: Mapping[str, ProviderPort],
        units: UnitServices,
        table: ProviderTable,
        record: SessionRecorder,
        custody: BlobCustody,
        pins: Mapping[str, str],
        probe: RemoteServerProbe | None = None,
    ) -> None:
        self.providers = providers
        self.units = units
        self.table = table
        self.record = record
        self.custody = custody
        self.probe = probe
        self.pins = pins
        self.releases = NoReleaseRead()

    async def configuration(self, state: SessionState) -> WorkerConfiguration:
        try:
            data = await self.custody.get(TenantId(state.unit.tenant), state.configuration_hash)
        except BlobLost as error:
            raise ProviderRefused("CONFIGURATION_CHANGED", "configuration") from error
        if hash_bytes(data) != state.configuration_hash:
            raise ProviderRefused("CONFIGURATION_CHANGED", "configuration")
        try:
            cfg = parse_worker_configuration(data)
            if isinstance(cfg, HistoricalStageConfiguration):
                row = await self.units.read_plan(state.unit)
                if row.configuration_hash != state.configuration_hash or (
                    state.provider is not None and cfg.provider != state.provider
                ):
                    raise ConfigInvalid("shape")
            return cfg
        except ConfigInvalid as error:
            raise ProviderRefused("CONFIGURATION_CHANGED", "configuration") from error

    async def materialize(
        self, state: SessionState, cfg: WorkerConfiguration
    ) -> tuple[ProviderPort, SessionSpec, SealedPlan]:
        row = await self.units.read_plan(state.unit)
        if row.plan_hash != state.composition_hash:
            raise ProviderRefused("CONFIGURATION_CHANGED", "composition")
        comp = compose_step_two(cfg, row)
        adapter = self.providers.get(cfg.provider)
        provider = self.table.row(cfg.provider)
        if adapter is None or provider is None or adapter.pin.version != provider.pin:
            raise ProviderRefused("PROVIDER_PIN_MISMATCH")
        spec = await adapter.materialize(cfg, comp, None, state.unit, state.session)
        if state.session_ref is not None and (
            spec.ref.handle != {"thread_id": state.session_ref}
            or spec.instruction_hash != state.instruction_hash
            or spec.tools_hash != state.tools_hash
        ):
            raise ProviderRefused("CONFIGURATION_CHANGED", "session")
        plan = cast(SealedPlan, decode_value(SealedPlan, {**row.plan, "hash": row.plan_hash}))
        return adapter, spec, plan

    async def gated(self, state: SessionState) -> SessionState:
        gate = await self.units.read_gate(state.unit)
        return replace(state, stop=True) if gate_gone(gate) else state

    def sink(self, state: SessionState) -> RecordSink:
        return self.record.sink(state.unit, state.session, provider=state.provider)

    async def refusal(self, state: SessionState, error: ProviderRefused) -> None:
        sink = self.sink(state)
        await sink.open_and_close(
            "fault",
            (state.session, "", 0, "refused"),
            uses=error.uses,
            facts={"kind": "refused", "code": error.code, "reason": error.reason},
        )
        await sink.flush()

    async def prepare_session(self, start: UnitStart) -> SessionState:
        state = await self.gated(opening_state(start))
        if state.stop:
            return state
        try:
            cfg = await self.configuration(state)
            state = replace(state, provider=cfg.provider)
            if not isinstance(cfg, HistoricalStageConfiguration) and cfg.mcp_servers:
                if self.probe is None:
                    raise ProviderRefused("CONFIGURATION_CHANGED", "probe")
                await check_session_definitions(
                    cfg.mcp_servers, TenantId(state.unit.tenant), self.probe
                )
            adapter, spec, _ = await self.materialize(state, cfg)
            return await self.record_start(state, cfg, adapter, spec)
        except ProviderRefused as error:
            await self.refusal(state, error)
            raise

    async def record_start(
        self,
        state: SessionState,
        cfg: WorkerConfiguration,
        adapter: ProviderPort,
        spec: SessionSpec,
    ) -> SessionState:
        placements = [asdict(part) for part in spec.placements]
        try:
            await self.units.record_session_started(
                state.unit,
                state.session,
                spec.configuration_hash,
                spec.instruction_hash,
                spec.tools_hash,
                placements,
            )
        except LedgerRefusal as error:
            if error.code == "ATTEMPT_SETTLED":
                return replace(state, stop=True)
            if error.code == "SESSION_CONFLICT":
                raise ProviderRefused("CONFIGURATION_CHANGED", "session") from error
            raise
        sink = self.sink(state)
        await sink.open_and_close(
            "session_started",
            (state.unit.attempt, state.session),
            facts={
                "provider": cfg.provider,
                "pin": adapter.pin.version,
                "model": cfg.model.ref,
                "configuration_hash": spec.configuration_hash,
                "instruction_hash": spec.instruction_hash,
                "tools_hash": spec.tools_hash,
                "composition_hash": spec.composition_hash,
            },
            body=Content(
                write_canonical(
                    {"pins": dict(self.pins), "model": cfg.model.ref, "placements": placements}
                ),
                "application/json",
            ),
        )
        await sink.flush()
        return replace(
            state,
            pin=adapter.pin.version,
            instruction_hash=spec.instruction_hash,
            tools_hash=spec.tools_hash,
            session_ref=str(spec.ref.handle["thread_id"]),
        )

    async def relay_session(self, state: SessionState) -> SessionState:
        state = await self.gated(state)
        if state.stop:
            return state
        try:
            cfg = await self.configuration(state)
            adapter, source, _ = await self.materialize(state, cfg)
            next_state = replace(
                state,
                session=state.session + 1,
                session_ref=None,
                delivery=None,
                release_id=None,
                wait_id=None,
            )
            _, target, plan = await self.materialize(next_state, cfg)
            if (target.instruction_hash, target.tools_hash) != (
                state.instruction_hash,
                state.tools_hash,
            ):
                raise ProviderRefused("CONFIGURATION_CHANGED", "session")
            await adapter.copy_session(source.ref, target.ref)
            delivery = await adapter.deliver(target, plan)
            next_state = await self.record_start(next_state, cfg, adapter, target)
            if next_state.stop:
                return next_state
            sink = self.sink(state)
            await sink.open_and_close(
                "relay",
                (state.unit.attempt, state.session),
                facts={"to_session": next_state.session},
            )
            await sink.flush()
            return replace(next_state, delivery=delivery.document)
        except ProviderRefused as error:
            await self.refusal(state, error)
            raise

    async def deliver_plan(self, state: SessionState) -> SessionState:
        state = await self.gated(state)
        if state.stop or state.delivery is not None:
            return state
        try:
            adapter, spec, plan = await self.materialize(state, await self.configuration(state))
            delivery = await adapter.deliver(spec, plan)
            sink = self.sink(state)
            await sink.open_and_close(
                "plan_delivered",
                (state.unit.attempt, state.session, delivery.document),
                facts={"items": delivery.items},
                body=StoredBody(delivery.document, delivery.size, "application/json"),
            )
            await sink.flush()
            return replace(state, delivery=delivery.document)
        except ProviderRefused as error:
            await self.refusal(state, error)
            raise

    async def check_outputs(self, state: SessionState) -> SessionState:
        state = await self.gated(state)
        if state.stop:
            return state
        try:
            cfg = await self.configuration(state)
            submitted = {row.name for row in await self.record.list_submitted(state.unit)}
            return replace(state, owed=EntrySubmitDesk(cfg, submitted).owed())
        except ProviderRefused as error:
            await self.refusal(state, error)
            raise

    async def drive_session(
        self,
        state: SessionState,
        repairs: int,
        drives: int,
        attempt: int,
        beat: Callable[[PointHandle | None], None],
    ) -> DriveOutcome:
        state = await self.gated(state)
        if state.stop:
            return DriveOutcome("ended", None, state)
        sink = self.sink(state)
        try:
            cfg = await self.configuration(state)
            adapter, spec, _ = await self.materialize(state, cfg)
            submitted = {row.name for row in await self.record.list_submitted(state.unit)}
            release = (
                await self.releases.decision(state.unit, state.release_id)
                if state.release_id
                else None
            )
            ctx = SessionDriveContext(
                state.owed if repairs else (),
                repairs,
                state.delivery,
                release,
                3000 if repairs else 21000,
                (drives, attempt),
                sink,
                GateMailbox(self.units, state.unit),
                UnmeteredBudget(),
                FixedWindowKeeper(),
                EntrySubmitDesk(cfg, submitted),
                beat,
            )
            task = asyncio.create_task(adapter.drive(spec.ref, spec, ctx))
            try:
                result = await asyncio.shield(task)
            except asyncio.CancelledError:
                ctx.cancel_requested = True
                await task
                await sink.flush()
                raise
            await sink.flush()
            wait_id = result.wait_id
            if result.kind in ("paused", "waiting"):
                state = await self.gated(state)
                if state.stop:
                    return DriveOutcome("ended", None, state)
                if result.kind == "paused" and wait_id is None:
                    wait_id = f"paused:{state.session}"
                if wait_id is None:
                    raise ValueError("waiting drive requires a wait id")
                await self.units.record_condition(state.unit, state.session, wait_id, result.kind)
            return DriveOutcome(
                result.kind, result.end, replace(state, wait_id=wait_id, release_id=None)
            )
        except ProviderRefused as error:
            await self.refusal(state, error)
            raise
        except TurnUncertain:
            await sink.open_and_close(
                "fault",
                (state.session, "", 0, "uncertain"),
                facts={"kind": "uncertain", "code": None, "reason": None},
            )
            await sink.flush()
            raise

    async def read_release(self, state: SessionState) -> SessionState:
        gate = await self.units.read_gate(state.unit)
        if gate_gone(gate):
            return replace(state, stop=True)
        if (
            state.stop
            or gate.run_status == "paused"
            or gate.unit_status == "paused"
            or not state.wait_id
        ):
            return state
        release = (
            state.wait_id
            if state.wait_id.startswith("paused:")
            else await self.releases.release_of(state.unit, state.wait_id)
        )
        if release:
            await self.units.record_condition(state.unit, state.session, state.wait_id, "resumed")
        return replace(state, release_id=release)

    @staticmethod
    def session_ref(state: SessionState) -> SessionRef:
        return SessionRef(state.unit, state.session, {"thread_id": state.session_ref})

    async def collect_and_snapshot(self, state: SessionState) -> SessionState:
        state = await self.gated(state)
        if not state.stop and state.provider:
            await self.providers[state.provider].collect(self.session_ref(state))
        return state

    async def end_session(self, close: SessionClose) -> None:
        state = close.state
        await self.units.read_gate(state.unit)
        sink = self.sink(state)
        gap: tuple[str, ...] = ()
        if state.provider and state.session_ref:
            gap = await self.providers[state.provider].history_gap(self.session_ref(state), sink)
        keys: list[JsonValue] = list(gap[:100])
        facts: dict[str, JsonValue] = {
            "complete": not gap,
            "gap": keys,
            "gap_count": len(gap),
            "settlement": close.settlement,
            "owed": list(state.owed),
        }
        while keys and len(write_canonical(facts)) > 16384:
            keys.pop()
        await sink.open_and_close("session_ended", (state.unit.attempt, state.session), facts=facts)
        await sink.flush()

    async def teardown(self, state: SessionState) -> None:
        await self.units.read_gate(state.unit)
