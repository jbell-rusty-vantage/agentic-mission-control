"""Prepare, deliver, drive and close a recorded agent session."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from typing import cast

from mission_control.application.engine.child_broker import BoundChildren, ChildBroker
from mission_control.application.engine.cited_handoff import (
    CitedHandoffView,
    sealed_view,
    verify_handoff_inputs,
)
from mission_control.application.engine.planned_graph import compile_candidate
from mission_control.application.engine.session_collaborators import (
    EntrySubmitDesk,
    GateMailbox,
    NoReleaseRead,
    UnmeteredBudget,
    gate_gone,
)
from mission_control.application.engine.session_definitions import check_session_definitions
from mission_control.application.engine.session_window import SessionWindowKeeper
from mission_control.application.engine.standard_revisions import write_standards
from mission_control.application.engine.unit_services import UnitServices
from mission_control.application.engine.workspace_artifacts import INDEX, capture_workspace
from mission_control.application.people.secrets_module import SecretResolver, SecretUnavailable
from mission_control.application.ports.blob_custody_port import BlobScope
from mission_control.application.ports.faults import ServiceUnavailable, StoreUnavailable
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
from mission_control.application.ports.sandbox_provisioner_port import (
    SandboxGone,
    SandboxProvisionerPort,
)
from mission_control.application.record.blob_custody import BlobCustody, BlobLost
from mission_control.application.record.session_recorder import RecordSink, SessionRecorder
from mission_control.domain.agents.agent_configuration import (
    ConfigInvalid,
    EffectiveAgentConfig,
    HistoricalStageConfiguration,
    WorkerConfiguration,
    parse_worker_configuration,
)
from mission_control.domain.agents.secret_names import secret_names
from mission_control.domain.context.composition_stand_in import compose_step_two
from mission_control.domain.context.window_rules import WindowSettings
from mission_control.domain.engine.canonical_json import (
    Hash,
    decode_value,
    hash_bytes,
    write_canonical,
)
from mission_control.domain.engine.compiler.compile_types import Address
from mission_control.domain.engine.compiler.findings import Refusal, make_fingerprint
from mission_control.domain.engine.review_assessment import judge_brief
from mission_control.domain.engine.scheduler.state import RunId
from mission_control.domain.engine.sealed_plan import SealedPlan
from mission_control.domain.engine.session_wire import (
    DriveOutcome,
    SessionClose,
    SessionState,
    opening_state,
)
from mission_control.domain.engine.unit_wire import UnitRef, UnitStart
from mission_control.domain.json_value import JsonValue
from mission_control.domain.record.entry_types import Content, EntryKey, EntryRow, StoredBody
from mission_control.domain.sandbox.research_workspace import stage_layout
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
    resume_from_pause: bool = False
    cancel_requested: bool = False
    handoff: CitedHandoffView | None = None
    relay_note: Hash | None = None
    memory: Mapping[str, JsonValue] | None = None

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
        children: ChildBroker | None = None,
        memory_pin: Callable[[UnitRef, int], Awaitable[Mapping[str, JsonValue] | None]]
        | None = None,
        sandboxes: SandboxProvisionerPort | None = None,
        secrets: SecretResolver | None = None,
    ) -> None:
        self.providers = providers
        self.units = units
        self.table = table
        self.record = record
        self.custody = custody
        self.memory_pin = memory_pin
        self.children = children
        self.probe = probe
        self.pins = pins
        self.releases = NoReleaseRead()
        self.sandboxes = sandboxes
        self.secrets = secrets
        # The values each session's activity resolved, so its sinks redact them exactly (R-10-44).
        self._exact: dict[tuple[str, str, int, int], tuple[str, ...]] = {}

    async def keys(self, state: SessionState, cfg: WorkerConfiguration) -> Mapping[str, str]:
        """Every secret the configuration uses, resolved once in this activity (10, 7.10)."""
        names = secret_names(cfg)
        if not names:
            return {}
        if self.secrets is None:
            raise ProviderRefused("SECRET_UNAVAILABLE", "unknown")
        unit = state.unit
        try:
            keys = await self.secrets.resolve(
                BlobScope(TenantId(unit.tenant), unit.application), names
            )
        except SecretUnavailable as error:
            raise ProviderRefused("SECRET_UNAVAILABLE", error.reason) from None
        self._exact[(str(unit.run_id), unit.address, unit.attempt, state.session)] = tuple(
            value for value in keys.values() if len(value) >= 8
        )
        return keys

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
        sealed = getattr(cfg, "sandbox", None)
        if sealed is not None and self.sandboxes is None:
            raise ProviderRefused("SANDBOX_UNAVAILABLE", "lost")
        sandbox = (
            self.sandboxes.ref_of(state.unit, sealed.provider)
            if sealed is not None and self.sandboxes is not None
            else None
        )
        keys = await self.keys(state, cfg)
        spec = await adapter.materialize(cfg, comp, sandbox, state.unit, state.session, keys=keys)
        if state.session_ref is not None and (
            spec.ref.handle != {"thread_id": state.session_ref}
            or spec.instruction_hash != state.instruction_hash
            or spec.tools_hash != state.tools_hash
        ):
            raise ProviderRefused("CONFIGURATION_CHANGED", "session")
        plan = cast(SealedPlan, decode_value(SealedPlan, {**row.plan, "hash": row.plan_hash}))
        anchor = (plan.fork_variant or {}).get("anchor")
        if isinstance(anchor, str) and state.session == 1:
            spec = replace(
                spec,
                ref=replace(
                    spec.ref,
                    handle={
                        **spec.ref.handle,
                        "fork_anchor": anchor,
                        "copied_frontier": cast(
                            JsonValue, (plan.fork_variant or {}).get("frontier")
                        ),
                    },
                ),
            )
        return adapter, spec, plan

    async def gated(self, state: SessionState) -> SessionState:
        gate = await self.units.read_gate(state.unit)
        return replace(state, stop=True) if gate_gone(gate) else state

    def sink(self, state: SessionState) -> RecordSink:
        unit = state.unit
        return self.record.sink(
            unit,
            state.session,
            provider=state.provider,
            exact=self._exact.get(
                (str(unit.run_id), unit.address, unit.attempt, state.session), ()
            ),
        )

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
                # The probe sends each server's header with the values this activity resolved
                # (10, 7.5 rule 3); the work process's client holds no resolver of its own.
                keys = await self.keys(state, cfg)
                with_keys = getattr(self.probe, "with_keys", None)
                probe = with_keys(keys) if with_keys is not None else self.probe
                await check_session_definitions(cfg.mcp_servers, TenantId(state.unit.tenant), probe)
            sealed = getattr(cfg, "sandbox", None)
            if sealed is not None:
                if self.sandboxes is None:
                    raise ProviderRefused("SANDBOX_UNAVAILABLE", "lost")
                # 10, A2: claim and start the attempt's sandbox (FV-D263: every agent stage).
                await self.sandboxes.provide(state.unit, sealed)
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
                **(
                    {"sandbox": fact}
                    if (fact := _sandbox_fact(cfg, self.sandboxes, state.unit)) is not None
                    else {}
                ),
            },
            body=Content(
                write_canonical(
                    {
                        "pins": dict(self.pins),
                        "model": cfg.model.ref,
                        "placements": placements,
                        # 10, 5.6 and 7.10: the body names the sandbox, null with none (R-10-65).
                        "sandbox": _sandbox_fact(cfg, self.sandboxes, state.unit),
                    }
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
            if await sink.entry("relay", (state.unit.attempt, state.session)) is None:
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
            if plan.verified_delivery:
                # The provider records each receipt after the receiving workspace opens.
                return replace(state, delivery=delivery.document)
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
            adapter, spec, plan = await self.materialize(state, cfg)
            if plan.verified_delivery and (
                state.delivery is None
                or (await adapter.deliver(spec, plan)).document != state.delivery
            ):
                raise ProviderRefused("CONFIGURATION_CHANGED", "delivery")
            submitted = {row.name for row in await self.record.list_submitted(state.unit)}
            release = (
                await self.releases.decision(state.unit, state.release_id)
                if state.release_id and not state.release_id.startswith("paused:")
                else None
            )
            await verify_handoff_inputs(self.record, state.unit, plan)
            handoff = await sealed_view(self.record, state.unit, plan)

            async def receipt_reader(
                source: str, revision: int, target: str
            ) -> Mapping[str, JsonValue] | None:
                unit = state.unit
                return await self.record.port.committed_receipt(
                    BlobScope(TenantId(unit.tenant), unit.application),
                    RunId(unit.run_id),
                    unit.address,
                    unit.attempt,
                    source,
                    revision,
                    target,
                )

            async def fragment_check(output: str, data: bytes) -> Sequence[Refusal]:
                diagnostics: list[Refusal] = []
                for address, digest in (plan.fragment_hosts or {}).get(output, {}).items():
                    config_bytes = await self.custody.get(TenantId(state.unit.tenant), digest)
                    if hash_bytes(config_bytes) != digest:
                        raise ProviderRefused("CONFIGURATION_CHANGED", "fragment_host")
                    config = json.loads(config_bytes)
                    compiled, _ = compile_candidate(data, config, Address(address))
                    diagnostics.extend(compiled.refusals)
                    diagnostics.extend(
                        Refusal(
                            item.code,
                            None,
                            item.where,
                            item.what,
                            "The planned fragment needs a complete locked graph.",
                            False,
                            item.remedy,
                            "03#s5",
                            "fixable",
                            make_fingerprint(item.code, None, item.where, hash_bytes(data)),
                        )
                        for item in compiled.open_items
                    )
                return diagnostics

            delivery_data = (
                json.loads(await self.custody.get(TenantId(state.unit.tenant), state.delivery))
                if state.delivery
                else {}
            )
            window = SessionWindowKeeper(
                getattr(cfg, "window", None) or WindowSettings(),
                child="/sub:" in state.unit.address,
                address=state.unit.address,
                session=state.session,
                inputs=delivery_data.get("items", []),
                feedback=json.loads(write_canonical(plan.loop_round.previous))
                if plan.loop_round and plan.loop_round.previous
                else None,
            )
            ctx = SessionDriveContext(
                state.owed if repairs else (),
                repairs,
                state.delivery,
                release,
                3000 if repairs else 21000,
                (drives, attempt),
                sink,
                GateMailbox(self.units, state.unit, state.session, (drives, attempt)),
                UnmeteredBudget(),
                window,
                EntrySubmitDesk(
                    cfg,
                    submitted,
                    handoff,
                    receipt_reader,
                    judge_brief(cfg, plan),
                    fragment_check=fragment_check if plan.fragment_hosts else None,
                    map_collections=plan.map_collections,
                ),
                beat,
                handoff=handoff,
                resume_from_pause=(state.release_id or "").startswith("paused:"),
            )
            if isinstance(cfg, EffectiveAgentConfig) and cfg.roster and self.children:

                def child_scope(name: str, child_cfg: WorkerConfiguration) -> SessionDriveContext:
                    child_sink = self.record.sink(
                        state.unit, state.session, sub="sub:" + name, provider=cfg.provider
                    )
                    child_sink.batch.owner = sink.batch.owner
                    return replace(
                        ctx,
                        record=child_sink,
                        mailbox=GateMailbox.for_child(
                            self.units, state.unit, state.session, name, 1, (drives, attempt)
                        ),
                        outputs=EntrySubmitDesk(child_cfg, set()),
                        broker=None,
                        keeper=SessionWindowKeeper(
                            getattr(child_cfg, "window", None) or WindowSettings(),
                            child=True,
                            address=state.unit.address + "/sub:" + name,
                            session=state.session,
                            inputs=[],
                            feedback=None,
                        ),
                        repair=(),
                        release=None,
                        delivery=None,
                        handoff=None,
                        memory=None,
                    )

                ctx.broker = BoundChildren(
                    self.children, state.unit, state.session, cfg, child_scope
                )
            if state.session > 1:
                if (
                    self.memory_pin
                    and isinstance(cfg, EffectiveAgentConfig)
                    and cfg.role == "worker"
                    and cfg.memory_handoff != "none"
                ):
                    pinned = await self.memory_pin(state.unit, state.session)
                    if pinned:
                        digest = Hash(str(pinned["hash"]))
                        raw = await self.custody.get(TenantId(state.unit.tenant), digest)
                        if hash_bytes(raw) != digest:
                            raise ProviderRefused("CONFIGURATION_CHANGED", "memory_version")
                        text = str(json.loads(raw)["summary"])
                        if len(text.encode()) > cfg.memory_budget * 4:
                            raise ProviderRefused("WINDOW_EXHAUSTED", "memory_budget")
                        ctx.memory = {**pinned, "text": text}
                        window.sections["memory"] = dict(pinned)
                        await sink.open_and_close(
                            "memory_opened",
                            (state.session, cast(int, pinned["version"])),
                            facts={
                                "source_session": pinned["source_session"],
                                "version": pinned["version"],
                                "hash": digest,
                            },
                            body=StoredBody(digest, len(raw), "application/json"),
                        )
                        await sink.flush()
                prior = self.sink(replace(state, session=state.session - 1))
                relay = await prior.entry("relay", (state.unit.attempt, state.session - 1))
                if relay is not None and relay.body is not None:
                    ctx.relay_note = relay.body.hash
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
                    wait_id = f"paused:{state.session}:{drives}"
                if wait_id is None:
                    raise ValueError("waiting drive requires a wait id")
                gate = await self.units.read_gate(state.unit)
                if result.kind == "paused" and gate.budget_exhausted:
                    digest, _ = await adapter.workspace_snapshot(
                        self.session_ref(state), pin_session=True
                    )
                    await self.units.record_condition(
                        state.unit, state.session, wait_id, "paused", digest
                    )
                else:
                    await self.units.record_condition(
                        state.unit, state.session, wait_id, result.kind
                    )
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
        except (ServiceUnavailable, StoreUnavailable):
            raise  # passing: retried, never recorded (SD-11)
        except Exception as error:
            # A provider defect (a model API's 401, a library fault) ends the attempt without a
            # retry; it is recorded as the provider's refusal, with the error's class as its code.
            # Record which, so the record says why the unit waits on a person (2026-12-10: the
            # coordinator saw `fault` and nothing else). The first line only, bounded. Writing it
            # never hides the error itself.
            try:
                await sink.open_and_close(
                    "fault",
                    (state.session, "", 0, "refused"),
                    facts={
                        "kind": "refused",
                        "code": type(error).__name__,
                        "reason": str(error).splitlines()[0][:300] if str(error) else None,
                    },
                )
                await sink.flush()
            except Exception:  # the original error is the one that matters
                pass
            raise

    async def read_release(self, state: SessionState) -> SessionState:
        gate = await self.units.read_gate(state.unit)
        if gate_gone(gate):
            return replace(state, stop=True)
        if (
            state.stop
            or gate.run_status == "paused"
            or (gate.unit_status == "paused" and not (state.wait_id or "").startswith("paused:"))
            or not state.wait_id
        ):
            return state
        release = (
            state.wait_id
            if state.wait_id.startswith("paused:")
            else await self.releases.release_of(state.unit, state.wait_id)
        )
        if release:
            if gate.budget_snapshot and state.provider:
                if gate.workspace_held:
                    return state
                digest, _ = await self.providers[state.provider].workspace_snapshot(
                    self.session_ref(state), pin_session=True
                )
                if digest != gate.budget_snapshot:
                    raise ProviderRefused("CONFIGURATION_CHANGED", "budget_workspace")
            await self.units.record_condition(state.unit, state.session, state.wait_id, "resumed")
            if gate.workspace_held:
                return state
        return replace(state, release_id=release)

    @staticmethod
    def session_ref(state: SessionState) -> SessionRef:
        return SessionRef(state.unit, state.session, {"thread_id": state.session_ref})

    async def collect_and_snapshot(self, state: SessionState) -> SessionState:
        state = await self.gated(state)
        if not state.stop and state.provider:
            adapter = self.providers[state.provider]
            row = await self.units.read_plan(state.unit)
            files = await adapter.collect(self.session_ref(state))
            configuration = await self.configuration(state)
            layout = stage_layout(configuration)
            if layout and layout.capture:
                await capture_workspace(self.sink(state), self.custody, layout, files)
            names = row.plan.get("standard_outputs")
            if isinstance(names, list) and all(isinstance(n, str) for n in names):
                await write_standards(
                    self.record,
                    self.sink(state),
                    configuration,
                    [str(n) for n in names],
                    files,
                )
            if row.plan.get("collect_workspace") is True:
                position = row.plan.get("loop_round")
                if row.plan.get("review_source") or (
                    isinstance(position, dict) and position.get("mode") == "continue"
                ):
                    digest, size = await adapter.workspace_snapshot(
                        self.session_ref(state), pin_session=True
                    )
                else:
                    digest, size = await adapter.workspace_snapshot(self.session_ref(state))
                sink = self.sink(state)
                await sink.open_and_close(
                    "workspace_snapshot",
                    (state.unit.attempt, state.session),
                    facts={"size": size},
                    body=StoredBody(digest, size, "application/json"),
                )
                await sink.flush()
        return state

    async def end_session(self, close: SessionClose) -> None:
        state = close.state
        await self.units.read_gate(state.unit)
        sink = self.sink(state)
        gap: tuple[str, ...] = ()
        if state.provider and state.session_ref:
            ref = self.session_ref(state)
            if state.stop or close.settlement in {"stopped", "fault", "refused", "uncertain"}:
                await self._capture_interrupted(state, sink, self.providers[state.provider], ref)
            if state.session == 1:
                row = await self.units.read_plan(state.unit)
                variant = row.plan.get("fork_variant")
                if isinstance(variant, dict) and isinstance(variant.get("anchor"), str):
                    ref = replace(
                        ref,
                        handle={
                            **ref.handle,
                            "fork_anchor": variant["anchor"],
                            "copied_frontier": variant.get("frontier"),
                        },
                    )
            gap = await self.providers[state.provider].history_gap(ref, sink)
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

    async def _capture_interrupted(
        self, state: SessionState, sink: RecordSink, adapter: ProviderPort, ref: SessionRef
    ) -> None:
        """Attempt a final inspection when the normal collection activity was skipped."""
        try:
            layout = stage_layout(await self.configuration(state))
        except ProviderRefused:
            return
        if (
            not layout
            or not layout.capture
            or await sink.entry("artifact", (hash_bytes(INDEX.encode()),))
        ):
            return
        try:
            async with asyncio.timeout(15):
                files = await adapter.collect(ref)
        except (ProviderRefused, BlobLost, SandboxGone, RuntimeError, OSError, ValueError):
            files = None
        await capture_workspace(sink, self.custody, layout, files)

    async def teardown(self, state: SessionState) -> None:
        await self.units.read_gate(state.unit)
        if self.sandboxes is not None:
            # 10, A4: the attempt's sandbox is released whatever its outcome, then a short sweep.
            await self.sandboxes.release_attempt(state.unit)
            await self.sandboxes.sweep_sandboxes(
                TenantId(state.unit.tenant), state.unit.application, 10, False
            )


def _sandbox_fact(
    cfg: WorkerConfiguration, sandboxes: SandboxProvisionerPort | None, unit: UnitRef
) -> JsonValue:
    """`session_started`'s member `sandbox` (R-10-65); null with no sandbox."""
    sealed = getattr(cfg, "sandbox", None)
    if sealed is None or sandboxes is None:
        return None
    return {
        "id": sandboxes.ref_of(unit, sealed.provider).id,
        "network": sealed.network,
        "provider": sealed.provider,
        "recipe_hash": sealed.recipe_hash,
        "size": sealed.size,
    }
