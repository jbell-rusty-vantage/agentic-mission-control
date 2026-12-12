"""Compile a workflow draft, record its findings and verify its lock before launch.

WorkflowComposer checks drafts and LaunchGate requests a locked compile. DraftCompiler reads
the world, calls the compiler and window composer, stores detail bytes, and records the check.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import cast
from uuid import UUID

from mission_control.application.ports.blob_custody_port import BlobStore
from mission_control.application.ports.check_results_port import CheckResultsPort, PassingCheck
from mission_control.application.ports.window_composer_port import (
    ForecastUnavailable,
    WindowComposerPort,
)
from mission_control.application.ports.world_port import WorldPort
from mission_control.application.refusals import RefusalFactory
from mission_control.domain.engine.canonical_json import (
    Hash,
    decode_value,
    hash_bytes,
    write_canonical,
)
from mission_control.domain.engine.compiler.authoring_requests import source_locations
from mission_control.domain.engine.compiler.compile_types import (
    Address,
    CompileResult,
    CompileWorld,
    ForecastFindings,
    GraphIR,
    Lock,
    ResolvedStage,
    SourceLocation,
    WorldRead,
)
from mission_control.domain.engine.compiler.compile_types import PrincipalId as WorldViewer
from mission_control.domain.engine.compiler.compile_types import TenantId as WorldTenant
from mission_control.domain.engine.compiler.compiler import Compiler
from mission_control.domain.engine.compiler.findings import (
    OpenItem,
    Outcome,
    Refusal,
    Remedy,
    write_detail,
)
from mission_control.domain.engine.compiler.findings import Warning as CompileWarning
from mission_control.domain.engine.compiler.manifest_types import JsonPointer
from mission_control.domain.launch.launch_types import WorkflowId
from mission_control.domain.surface.edge_types import (
    CallContext,
    JsonValue,
    Refused,
)

Document = Mapping[str, JsonValue]


@dataclass(frozen=True)
class Submission:
    """The checked manifest, resolved lock and graph passed to launch."""

    manifest_hash: Hash
    lock: Lock
    graph: GraphIR
    result: CompileResult
    forecast_hash: Hash | None
    check_result: UUID
    workflow_id: WorkflowId
    world: CompileWorld | None = None


class NoWindowComposer:
    """The step 2 stand-in until the Window composer is built."""

    async def forecast(self, stages: Mapping[Address, ResolvedStage]) -> Document:
        """Report that this installation has no window forecast."""
        raise ForecastUnavailable


@dataclass(frozen=True)
class CheckResult:
    """The complete recorded compile before the reply is cut to its bound."""

    check_result: UUID
    outcome: Outcome
    manifest_hash: Hash
    refusals: tuple[Refusal, ...]
    open_items: tuple[OpenItem, ...]
    warnings: tuple[CompileWarning, ...]
    forecast: Document | None
    forecast_hash: Hash | None
    lock: Lock | None
    read_at: WorldRead
    workflow_id: WorkflowId
    locations: tuple[SourceLocation, ...] = ()


@dataclass(frozen=True)
class _Forecast:
    document: Document | None
    hash: Hash | None
    findings: ForecastFindings


@dataclass(frozen=True, kw_only=True)
class DraftCompiler:
    """Compile and record drafts for WorkflowComposer and recompile their locks for LaunchGate.

    The world reader supplies one catalog snapshot. The compiler checks the manifest, blob
    custody stores details, and the results port records the findings and any passing lock.
    """

    world: WorldPort
    compiler: Compiler
    window_composer: WindowComposerPort
    blobs: BlobStore
    results: CheckResultsPort
    refusals: RefusalFactory

    async def recompile_for_launch(
        self, call: CallContext, manifest: bytes, lock_hash: Hash, workflow_id: WorkflowId
    ) -> Submission:
        """Read the passing check and compile against its lock, refusing any changed pin.

        Args:
            call: The authenticated caller and tenant.
            manifest: The manifest supplied for launch.
            lock_hash: The lock from a passing draft check.
            workflow_id: The workflow identified by the check.

        Returns:
            The resolved graph, lock and recorded check needed for sealing.

        Raises:
            Refused: The lock or revision does not match, a pin moved, or compilation refused.
            WorldUnavailable: The world reader could not obtain a consistent snapshot.
        """
        digest = hash_bytes(manifest)
        row = await self._passing_check_for_lock(call, lock_hash, workflow_id, digest)
        lock = await self._stored_lock(call, lock_hash)
        world = await self.world.for_lock(
            manifest, lock, WorldTenant(str(call.tenant)), WorldViewer(str(call.catalog_viewer))
        )
        moved = _moved_pins(lock, world)
        if moved:
            raise self._catalog_moved(moved, digest)
        result = self.compiler.compile(manifest, world, "locked")
        if result.refusals:
            raise Refused(*result.refusals)
        if result.graph is None or result.resolved is None:
            raise RuntimeError("successful locked compilation lacks a graph")
        return Submission(
            manifest_hash=digest,
            lock=lock,
            graph=result.graph,
            result=result,
            forecast_hash=Hash(row.forecast_hash) if row.forecast_hash else None,
            check_result=row.id,
            workflow_id=workflow_id,
            world=world,
        )

    async def _passing_check_for_lock(
        self, call: CallContext, lock_hash: Hash, workflow_id: WorkflowId, digest: Hash
    ) -> PassingCheck:
        row = await self.results.check_result_by_lock(call, lock_hash, workflow_id, digest)
        if row is None:
            raise Refused(self.refusals.make("LOCK_NOT_FOUND", document=digest))
        if row.manifest_hash != digest:
            raise Refused(self.refusals.make("LOCK_REVISION_MISMATCH", document=digest))
        return row

    async def _stored_lock(self, call: CallContext, lock_hash: Hash) -> Lock:
        stored = await self.results.lock_by_hash(call, lock_hash)
        if stored is None:
            raise RuntimeError("passing check references a missing lock")
        entries = json.loads(stored.entries) if isinstance(stored.entries, str) else stored.entries
        return cast(Lock, decode_value(Lock, {"hash": lock_hash, "entries": entries}))

    def _catalog_moved(self, moved: Sequence[str], digest: Hash) -> Refused:
        finding = self.refusals.make(
            "CATALOG_MOVED",
            document=digest,
            why="Moving a pin is an edit to a draft, a new check, a new lock and a new approval",
        )
        return Refused(
            replace(
                finding,
                what="; ".join(sorted(moved)),
                remedy=Remedy("Run the draft check again; it makes a new lock"),
            )
        )

    async def check_draft(
        self, call: CallContext, manifest: bytes, workflow_id: WorkflowId
    ) -> CheckResult:
        """Compile a draft for its viewer, store full findings and record its passing lock.

        Args:
            call: The authenticated caller and tenant.
            manifest: The workflow manifest bytes.
            workflow_id: The workflow whose draft is being checked.

        Returns:
            The recorded findings, forecast and lock, before any reply content is trimmed.

        Raises:
            WorldUnavailable: The world reader could not obtain a consistent snapshot.
        """
        manifest_hash = hash_bytes(manifest)
        world = await self.world.for_draft(manifest, call.tenant, call.catalog_viewer)
        result = self.compiler.compile(manifest, world, "draft")
        forecast = await self._forecast_windows(call, result, world)
        refusals = await self._store_refusal_details(
            call, (*result.refusals, *forecast.findings.refusals)
        )
        warnings = (*result.warnings, *forecast.findings.warnings)
        outcome: Outcome = "refused" if refusals else "open" if result.open_items else "passed"
        lock = result.lock if outcome == "passed" else None
        recorded = await self.results.record_check(
            call=call,
            workflow_id=workflow_id,
            manifest_hash=manifest_hash,
            world_read=world.read_at,
            outcome=outcome,
            refusals=refusals,
            open_items=result.open_items,
            warnings=warnings,
            forecast_hash=forecast.hash,
            lock=lock,
        )
        return CheckResult(
            check_result=recorded,
            outcome=outcome,
            manifest_hash=manifest_hash,
            refusals=refusals,
            open_items=tuple(result.open_items),
            warnings=warnings,
            forecast=forecast.document,
            forecast_hash=forecast.hash,
            lock=lock,
            read_at=world.read_at,
            workflow_id=workflow_id,
            locations=source_locations(
                manifest,
                [
                    *(f.where for f in refusals),
                    *(i.where for i in result.open_items),
                    *(w.where for w in warnings),
                ],
            ),
        )

    async def _forecast_windows(
        self, call: CallContext, result: CompileResult, world: CompileWorld
    ) -> _Forecast:
        """An unavailable forecast adds a warning to an otherwise successful check."""
        forecast = None
        forecast_hash = None
        extra = ForecastFindings((), ())
        if result.resolved is not None:
            stages = {key: stage for key, stage in result.resolved.stages.items() if stage.whole}
            try:
                forecast = await self.window_composer.forecast(stages)
            except ForecastUnavailable:
                code = self.compiler.registries.entry("FORECAST_UNAVAILABLE")
                warning = CompileWarning(
                    code.code,
                    None,
                    JsonPointer(""),
                    code.meaning,
                    code.meaning,
                    Remedy(code.what_to_change),
                    f"refusal:{code.code}",
                )
                extra = ForecastFindings((), (warning,))
            else:
                extra = self.compiler.check_forecast(result, forecast, world)
                forecast_hash = await self.blobs.put(
                    call.tenant, write_canonical(forecast), "application/json"
                )

        return _Forecast(document=forecast, hash=forecast_hash, findings=extra)

    async def _store_refusal_details(
        self, call: CallContext, findings: Sequence[Refusal]
    ) -> tuple[Refusal, ...]:
        refusals = []
        for refusal in findings:
            detail = await self.blobs.put(call.tenant, write_detail(refusal), "application/json")
            refusals.append(replace(refusal, detail_ref=detail))
        return tuple(refusals)


def _moved_pins(lock: Lock, world: CompileWorld) -> list[str]:
    if world.current is None:
        raise RuntimeError("locked world lacks the current catalog")
    moved = []
    for entry in lock.entries.values():
        exact = world.current.resolved.get(entry.written)
        item = world.current.items.get(exact) if exact is not None else None
        if item is None:
            change = "no such item"
        elif exact != entry.exact or item.hash != entry.hash:
            change = f"{exact} {item.hash}"
        elif item.state != "active":
            change = item.state
        else:
            change = ", ".join(
                f"no longer {flag}"
                for flag, allowed in (
                    ("admitted", item.admitted),
                    ("runnable", item.runnable),
                    ("granted", item.granted),
                )
                if not allowed
            )
        if change:
            moved.append(f"{entry.written} (locked {entry.exact} {entry.hash}): {change}")
    return moved
