"""Deep Agents implementation of the twelve provider methods."""

from __future__ import annotations

import base64
import json
from collections.abc import Mapping
from copy import copy
from dataclasses import replace
from importlib.metadata import entry_points
from typing import TYPE_CHECKING, Any, cast
from uuid import uuid4, uuid5

from deepagents import GeneralPurposeSubagentProfile, HarnessProfile, register_harness_profile
from langchain_core.runnables import RunnableConfig

from mission_control.adapters.local.workspace_notebook import WorkspaceNotebook
from mission_control.adapters.postgres.scope import Scope
from mission_control.adapters.postgres.wrappers import functions, reads
from mission_control.application.people.secrets_module import SecretResolver, SecretUnavailable
from mission_control.application.ports.blob_custody_port import BlobBytes, BlobScope
from mission_control.application.ports.provider_port import (
    CollectedOutput,
    Composition,
    Delivery,
    DriveContext,
    DriveResult,
    KeepBlock,
    KeepResult,
    LadderStep,
    PointHandle,
    ProviderPin,
    ProviderRefused,
    ProviderRequest,
    SandboxRef,
    SessionRef,
    SessionSpec,
    SnapshotRef,
    TokenCount,
)
from mission_control.application.ports.remote_server_port import RemoteToolCaller
from mission_control.domain.agents.agent_configuration import WorkerConfiguration
from mission_control.domain.agents.candidate_contract import RegistrationRoute
from mission_control.domain.agents.secret_names import secret_names
from mission_control.domain.engine.canonical_json import Hash, write_canonical
from mission_control.domain.engine.sealed_plan import SealedPlan
from mission_control.domain.engine.unit_wire import UnitRef
from mission_control.domain.surface.edge_types import TenantId

from .checkpoint_store import CheckpointStore, ProviderSaver, config_for, session_config
from .classify import (
    checkpoint_ancestors,
    destination_history,
    gaps,
    missing_points,
    saved_files,
    saved_messages,
    unclosed_model_receipts,
)
from .delivery import deliver, read_input, recipient, workspace_path
from .drive import drive
from .graph_surface import DeepAgentGraph
from .kernel.keeper_slot import compact, count_text
from .materializer import materialize
from .model_factory import ModelCache
from .run_context import CURRENT_RUN
from .sandbox_backend import ContractSandbox
from .session_files import workspace_files

if TYPE_CHECKING:
    from mission_control.application.record.session_recorder import RecordSink


class DeepAgentsAdapter:
    pin = ProviderPin("provider:deep_agents", "0.7.43")

    def __init__(
        self,
        custody: BlobBytes,
        store: CheckpointStore,
        production: bool,
        caller: RemoteToolCaller | None = None,
        notebook: WorkspaceNotebook | None = None,
        sandboxes: Any = None,
        secrets: SecretResolver | None = None,
        registration: RegistrationRoute | None = None,
    ) -> None:
        if entry_points(group="deepagents.harness_profiles"):
            raise ProviderRefused("PROVIDER_DRIFT", "profile_source")
        register_harness_profile(
            "mission_control",
            HarnessProfile(general_purpose_subagent=GeneralPurposeSubagentProfile(enabled=False)),
        )
        self.custody = custody
        self.store = store
        self.caller = caller
        self.notebook = notebook
        self.sandboxes = sandboxes  # the Sandbox provisioner (10, 7.6)
        self.secrets = secrets
        self.registration = registration

        self.production = production
        self._vendor_models: ModelCache = {}

    async def aclose(self) -> None:
        for model in self._vendor_models.values():
            assert model.http_client is not None and model.http_async_client is not None
            model.http_client.close()
            await model.http_async_client.aclose()
        self._vendor_models.clear()

    async def materialize(
        self,
        cfg: WorkerConfiguration,
        comp: Composition,
        sandbox: SandboxRef | None,
        unit: UnitRef,
        session: int,
        *,
        keys: Mapping[str, str] | None = None,
    ) -> SessionSpec:
        backend = self.sandbox_backend(unit, sandbox)
        spec = materialize(
            self.pin,
            cfg,
            comp,
            unit,
            session,
            self.store,
            self.production,
            self._vendor_models,
            self.caller,
            backend,
            keys,
        )
        vars(spec.native)["mc_config"] = cfg
        vars(spec.native)["mc_keys"] = dict(keys or {})
        if comp.loop_origins:
            messages = []
            for origin in comp.loop_origins:
                snapshot = json.loads(await read_input(self.custody, unit.tenant, origin.digest))
                checkpoint = snapshot.get("point")
                source = snapshot["source"]
                source_unit = replace(unit, address=origin.address, attempt=origin.attempt)
                source_ref = SessionRef(
                    source_unit, origin.session, {"thread_id": source["thread"]}
                )
                if source != recipient(source_ref) or not isinstance(checkpoint, str):
                    raise ProviderRefused("CONFIGURATION_CHANGED", "loop_continuation")
                saver = self._saver(source_ref)
                selected = config_for(str(source_ref.handle["thread_id"]))
                selected["configurable"]["checkpoint_id"] = checkpoint
                if await saver.aget_tuple(selected) is None:
                    raise ProviderRefused("CONFIGURATION_CHANGED", "loop_checkpoint")
                messages.extend(await saved_messages(saver, selected))
            vars(spec.native)["mc_prior_loop_messages"] = messages
        return spec

    def sandbox_backend(self, unit: UnitRef, sandbox: SandboxRef | None) -> ContractSandbox | None:
        if sandbox is None:
            return None
        if self.sandboxes is None:
            raise ProviderRefused("SANDBOX_UNAVAILABLE", "lost")
        return ContractSandbox(self.sandboxes.handle(unit, sandbox))

    async def _sandbox_of(self, unit: UnitRef) -> ContractSandbox | None:
        if self.sandboxes is None:
            return None
        ref = await self.sandboxes.attempt_ref(unit)
        return self.sandbox_backend(unit, ref) if ref is not None else None

    async def resolve_keys(self, cfg: WorkerConfiguration, unit: UnitRef) -> Mapping[str, str]:
        """The keys a child's exchange uses, resolved once for it, as a session activity does."""
        names = secret_names(cfg)
        if not names:
            return {}
        if self.secrets is None:
            raise ProviderRefused("SECRET_UNAVAILABLE", "unknown")
        try:
            return await self.secrets.resolve(
                BlobScope(TenantId(unit.tenant), unit.application), names
            )
        except SecretUnavailable as error:
            raise ProviderRefused("SECRET_UNAVAILABLE", error.reason) from None

    async def deliver(self, spec: SessionSpec, plan: SealedPlan) -> Delivery:
        return await deliver(self.custody, spec, plan, self.registration)

    async def drive(self, session: SessionRef, spec: SessionSpec, ctx: DriveContext) -> DriveResult:
        if session.session != spec.session or session.unit != spec.unit:
            # Concurrent drives may share this compiled graph. Bind a per-drive copy to
            # the owner returned by an in-place resume, leaving the original saver intact.
            graph = copy(cast(Any, spec.native))
            graph.checkpointer = self._saver(session)
            spec = replace(spec, native=graph)
        return await drive(self.custody, session, spec, ctx, self.notebook)

    def _saver(self, session: SessionRef) -> ProviderSaver:
        unit = session.unit
        return self.store.for_session(
            Scope(TenantId(unit.tenant), unit.application),
            unit.run_id,
            unit.address,
            unit.attempt,
            session.session,
        )

    async def _read_session(
        self, session: SessionRef
    ) -> tuple[ProviderSaver, RunnableConfig, bool]:
        saver = self._saver(session)
        config = session_config(session)
        marker = config.get("metadata", {}).get("mc_resume_selection")
        if marker is None:
            return saver, config, True
        handle = config["configurable"]
        latest = await saver.selection.latest(handle["thread_id"], handle["checkpoint_ns"], marker)
        if latest is None:
            # A fresh selection denotes the snapshot before its former task writes ran.
            return saver, config, False
        handle["checkpoint_id"] = latest
        return saver, config, True

    async def collect(self, session: SessionRef) -> tuple[CollectedOutput, ...]:
        backend = await self._sandbox_of(session.unit)
        if backend is not None:
            # 10, 7.10: on a sandbox the workspace is in the sandbox, read before its release.
            files: Mapping[str, Any] = await workspace_files(backend)
        else:
            saver, config, live = await self._read_session(session)
            files = await saved_files(saver, config, live=live)
        outputs = []
        for path, file in files.items():
            if path.startswith("/inputs/"):
                continue
            raw = file["content"]
            data = base64.b64decode(raw) if file.get("encoding") == "base64" else raw.encode()
            media = "application/octet-stream"
            digest = await self.custody.put(TenantId(session.unit.tenant), data, media)
            outputs.append(CollectedOutput(path, digest, len(data), media))
        return tuple(outputs)

    async def workspace_snapshot(
        self, session: SessionRef, *, pin_session: bool = False
    ) -> tuple[Hash, int]:
        saver, config, live = await self._read_session(session)
        messages = await saved_messages(saver, config, live=live)
        generation = next(
            (
                m.additional_kwargs["mc_workspace_generation"]
                for m in messages
                if m.id
                and m.id.startswith("mc:opening:")
                and "mc_workspace_generation" in m.additional_kwargs
            ),
            None,
        )
        if not generation:
            raise ProviderRefused("CONFIGURATION_CHANGED", "workspace_generation")
        files = []
        for part in await self.collect(session):
            if workspace_path(part.path):
                files.append({"path": part.path, "hash": part.hash, "size": part.size})
        extra = {}
        if pin_session:
            point = await saver.aget_tuple(config)
            if point is None:
                raise ProviderRefused("CONFIGURATION_CHANGED", "loop_checkpoint")
            extra["point"] = point.checkpoint["id"]
        data = write_canonical(
            {
                **extra,
                "source": recipient(session),
                "generation": generation,
                "files": sorted(files, key=lambda entry: str(entry["path"])),
            }
        )
        digest = await self.custody.put(TenantId(session.unit.tenant), data, "application/json")
        return digest, len(data)

    def assemble(self, cfg: WorkerConfiguration, comp: Composition) -> ProviderRequest:
        raise ProviderRefused("STEP_ABSENT", "assemble")

    async def count(self, request: ProviderRequest) -> TokenCount:
        return TokenCount(
            count_text(request if isinstance(request, str) else write_canonical(request).decode()),
            "approximate",
        )

    async def keep(
        self, session: SessionRef, spec: SessionSpec, step: LadderStep, block: KeepBlock
    ) -> KeepResult:
        if step == "clear":
            raise ProviderRefused("STEP_ABSENT", step)
        run = CURRENT_RUN.get()
        state = await cast(DeepAgentGraph, spec.native).aget_state(
            config_for(str(session.handle["thread_id"]))
        )
        run.window, result = await compact(run, state.values["messages"], block)
        return result

    async def snapshot(self, session: SessionRef) -> SnapshotRef:
        ref = await self.sandboxes.attempt_ref(session.unit) if self.sandboxes else None
        if ref is None:
            raise ProviderRefused("STEP_ABSENT", "snapshot")
        return cast(SnapshotRef, await self.sandboxes.snapshot_workspace(session.unit, ref))

    async def restore(self, spec: SessionSpec, snap: SnapshotRef) -> None:
        ref = await self.sandboxes.attempt_ref(spec.unit) if self.sandboxes else None
        if ref is None:
            raise ProviderRefused("STEP_ABSENT", "restore")
        await self.sandboxes.restore_workspace(spec.unit, ref, snap)

    async def resume_at(self, spec: SessionSpec, point: PointHandle, *, fork: bool) -> SessionRef:
        unit = spec.unit
        thread = point.handle.get("thread_id")
        checkpoint = point.handle.get("checkpoint_id")
        namespace = point.handle.get("checkpoint_ns", "")
        if (
            point.kind != "provider_checkpoint"
            or not isinstance(thread, str)
            or not isinstance(checkpoint, str)
            or not isinstance(namespace, str)
        ):
            raise ProviderRefused("POINT_NOT_OF_UNIT")
        rows = await reads.provider_checkpoint_get(
            self.store.pool,
            Scope(TenantId(unit.tenant), unit.application),
            thread,
            namespace,
            checkpoint,
        )
        if not rows:
            raise ProviderRefused("POINT_NOT_OF_UNIT")
        row = rows[0]
        if (row.tenant_id, row.run_id, row.unit_address, row.attempt) != (
            unit.tenant,
            unit.run_id,
            unit.address,
            unit.attempt,
        ):
            raise ProviderRefused("POINT_NOT_OF_UNIT")
        source = SessionRef(unit, row.session, dict(point.handle))
        target = dict(source.handle)
        if fork and namespace:
            identity = write_canonical(
                [unit.address, unit.attempt, spec.session, thread, namespace, checkpoint]
            ).decode()
            destination = str(uuid5(unit.run_id, identity))
            receipt = await functions.copy_provider_point(
                self.store.pool,
                Scope(TenantId(unit.tenant), unit.application),
                unit.run_id,
                unit.address,
                unit.attempt,
                source.session,
                thread,
                namespace,
                checkpoint,
                spec.session,
                destination,
            )
            return SessionRef(
                unit,
                spec.session,
                {
                    "thread_id": destination,
                    "checkpoint_ns": namespace,
                    "checkpoint_id": checkpoint,
                    "copied_frontier": receipt["frontier"],
                    "source_set_hash": receipt["source_set_hash"],
                    "source_session": source.session,
                },
            )
        if fork:
            target["thread_id"] = str(
                uuid5(
                    unit.run_id,
                    f"{unit.address}/attempt:{unit.attempt}/session:{spec.session}/fork:{checkpoint}",
                )
            )
            await self._copy(source, SessionRef(unit, spec.session, target), checkpoint)
        # The thread identifies the durable session. A separate selection identifies this
        # request to start from the named point, including across later logical drives.
        target["selection_id"] = str(uuid4())
        return SessionRef(unit, spec.session if fork else source.session, target)

    async def _copy(self, source: SessionRef, target: SessionRef, checkpoint: str) -> None:
        unit = target.unit
        await functions.copy_provider_thread(
            self.store.pool,
            Scope(TenantId(unit.tenant), unit.application),
            str(source.handle["thread_id"]),
            str(target.handle["thread_id"]),
            checkpoint,
            unit.address,
            unit.attempt,
            target.session,
        )

    async def copy_session(self, source: SessionRef, target: SessionRef) -> None:
        saved = await self._saver(source).aget_tuple(config_for(str(source.handle["thread_id"])))
        if saved:
            await self._copy(source, target, saved.checkpoint["id"])

    async def history_gap(self, session: SessionRef, record: RecordSink) -> tuple[str, ...]:
        from mission_control.domain.record.entry_kinds import key_text

        saver, config, live = await self._read_session(session)
        saved = await saver.aget_tuple(config)
        if saved is None:
            return ()
        messages = await saved_messages(saver, saved.config, live=live)
        ancestors = await checkpoint_ancestors(saver, saved.config)
        own_messages, ancestors, model_history = await destination_history(
            saver, config, messages, ancestors
        )
        missing = [key_text(kind, key) for kind, key, _, _ in await gaps(own_messages, record)]
        missing.extend(
            key_text("point", key) for key, _, _, _ in await missing_points(ancestors, record)
        )
        receipt_history = model_history if live else model_history[:-1]
        missing.extend(
            await unclosed_model_receipts(
                receipt_history, session, record, inherited_opening="fork_anchor" in session.handle
            )
        )
        return tuple(missing)
