"""Compile against one world, store content, then record the result (03 A9)."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Literal, Protocol, cast
from uuid import UUID

from mission_control.domain.engine.canonical_json import (
    Hash,
    encode_value,
    hash_bytes,
    write_canonical,
)
from mission_control.domain.engine.compiler.compile_types import (
    Address,
    CompileWorld,
    ForecastFindings,
    Lock,
    ResolvedStage,
    WorldRead,
)
from mission_control.domain.engine.compiler.compiler import Compiler
from mission_control.domain.engine.compiler.findings import OpenItem, Refusal, Remedy, write_detail
from mission_control.domain.engine.compiler.findings import Warning as CompileWarning
from mission_control.domain.engine.compiler.manifest_types import JsonPointer
from mission_control.domain.launch.launch_types import WorkflowId
from mission_control.domain.surface.edge_types import CallContext, JsonValue, PrincipalId, TenantId

Outcome = Literal["passed", "refused", "open"]
Document = Mapping[str, JsonValue]


class World(Protocol):
    async def for_draft(
        self, document: bytes, tenant: TenantId, owner: PrincipalId
    ) -> CompileWorld: ...


class Blobs(Protocol):
    async def put(self, tenant: TenantId, data: bytes, media_type: str) -> Hash: ...


class Results(Protocol):
    async def record_check(
        self,
        call: CallContext,
        workflow_id: WorkflowId,
        manifest_hash: Hash,
        world_read: WorldRead,
        outcome: Outcome,
        refusals: Sequence[Refusal],
        open_items: Sequence[OpenItem],
        warnings: Sequence[CompileWarning],
        forecast_hash: Hash | None,
        lock: Lock | None,
    ) -> UUID: ...


class ForecastUnavailable(Exception):
    """The composer has no forecast for the graph."""


class WindowComposer(Protocol):
    async def forecast(self, stages: Mapping[Address, ResolvedStage]) -> Document: ...


class NoWindowComposer:
    """The step 2 stand-in until the Window composer is built."""

    async def forecast(self, stages: Mapping[Address, ResolvedStage]) -> Document:
        raise ForecastUnavailable


@dataclass(frozen=True)
class CheckReply:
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


@dataclass(frozen=True)
class DraftCheck:
    world: World
    compiler: Compiler
    window_composer: WindowComposer
    blobs: Blobs
    results: Results

    async def check(
        self, manifest: bytes, workflow_id: WorkflowId, owner: PrincipalId, call: CallContext
    ) -> CheckReply:
        manifest_hash = hash_bytes(manifest)
        world = await self.world.for_draft(manifest, call.tenant, owner)
        result = self.compiler.compile(manifest, world, "draft")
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

        refusals = []
        for refusal in (*result.refusals, *extra.refusals):
            detail = await self.blobs.put(call.tenant, write_detail(refusal), "application/json")
            refusals.append(replace(refusal, detail_ref=detail))
        warnings = (*result.warnings, *extra.warnings)
        outcome: Outcome = "refused" if refusals else "open" if result.open_items else "passed"
        lock = result.lock if outcome == "passed" else None
        row = await self.results.record_check(
            call,
            workflow_id,
            manifest_hash,
            world.read_at,
            outcome,
            refusals,
            result.open_items,
            warnings,
            forecast_hash,
            lock,
        )
        return CheckReply(
            row,
            outcome,
            manifest_hash,
            tuple(refusals),
            tuple(result.open_items),
            warnings,
            forecast,
            forecast_hash,
            lock,
            world.read_at,
            workflow_id,
        )


@dataclass(frozen=True)
class BoundedCheckReply:
    check_result: UUID
    outcome: Outcome
    workflow_id: WorkflowId
    manifest_hash: Hash
    read_at: WorldRead
    counts: Mapping[str, int]
    refusals: tuple[Document, ...]
    open_items: tuple[Document, ...]
    warnings: tuple[Document, ...]
    forecast: Document | None
    forecast_hash: Hash | None
    lock: Document | None
    omitted: Mapping[str, int]
    characters: int


def _short_line(fields: dict[str, JsonValue]) -> dict[str, JsonValue]:
    """Keep each summary line inside its allocated 300 characters."""
    while len(json.dumps(fields, ensure_ascii=False)) > 300:
        key = max(fields, key=lambda k: len(str(fields[k])))
        value = str(fields[key])
        excess = len(json.dumps(fields, ensure_ascii=False)) - 300
        fields[key] = value[: max(0, len(value) - excess - 1)] + "…"
    return fields


def bounded_reply(reply: CheckReply) -> BoundedCheckReply:
    """Render the recorded value within 03 section 14.2's character limits."""
    refusals: list[Document] = []
    for refusal in reply.refusals[:3]:
        detail = json.loads(write_detail(refusal))
        refusals.append({**detail, "detail_ref": refusal.detail_ref})
    for refusal in reply.refusals[3:13]:
        refusals.append(
            _short_line(
                {
                    "code": refusal.code,
                    "reason": refusal.reason,
                    "where": refusal.where,
                    "see": refusal.see,
                }
            )
        )
    open_items = [
        _short_line({"code": i.code, "where": i.where, "what": i.what})
        for i in reply.open_items[:10]
    ]
    warnings = [
        _short_line({"code": w.code, "reason": w.reason, "where": w.where, "remedy": w.remedy.text})
        for w in reply.warnings[:5]
    ]
    lock = None
    count = len(reply.lock.entries) if reply.lock else 0
    if reply.lock is not None:
        entry = next(iter(reply.lock.entries.values()), None)
        lock = {
            "hash": reply.lock.hash,
            "count": count,
            "first": {"written": entry.written, "exact": entry.exact} if entry else None,
        }
    counts = {
        "refusals": len(reply.refusals),
        "open_items": len(reply.open_items),
        "warnings": len(reply.warnings),
        "lock_entries": count,
    }
    forecast = dict(list(reply.forecast.items())[:10]) if reply.forecast is not None else None
    summarized_first = False
    while True:
        omitted = {
            "refusals": counts["refusals"] - len(refusals),
            "open_items": counts["open_items"] - len(open_items),
            "warnings": counts["warnings"] - len(warnings),
            "lock_entries": count - int(lock is not None and lock["first"] is not None),
            "forecast": max(0, len(reply.forecast or {}) - len(forecast or {})),
        }
        if summarized_first:
            omitted["oversized_refusal_fields"] = 1
        visible = BoundedCheckReply(
            reply.check_result,
            reply.outcome,
            reply.workflow_id,
            reply.manifest_hash,
            reply.read_at,
            counts,
            tuple(refusals),
            tuple(open_items),
            tuple(warnings),
            forecast,
            reply.forecast_hash,
            cast(Document | None, lock),
            omitted,
            0,
        )
        size = len(json.dumps(encode_value(visible), ensure_ascii=False)) - 1
        total = size + len(str(size))
        total = size + len(str(total))
        if total <= 8000:
            return replace(visible, characters=total)
        if forecast:
            forecast.popitem()
        elif warnings:
            warnings.pop()
        elif open_items:
            open_items.pop()
        elif len(refusals) > 1:
            refusals.pop()
        elif refusals and not summarized_first:
            # User text (including a pointer or an edit value) can exceed the whole reply limit.
            # Keep the stored finding exact. A partial edit must never look executable.
            first = reply.refusals[0]
            where = str(first.where)
            # If a segment cannot fit, point to its nearest representable ancestor.
            if len(where) > 300:
                where = where[:301].rsplit("/", 1)[0]
            refusals[0] = {
                "where": where,
                "remedy": {
                    "text": "Read the complete refusal and edit using detail_ref.",
                    "edit": None,
                },
                "code": first.code,
                "reason": first.reason,
                "kind": first.kind,
                "retry_safe": first.retry_safe,
                "see": first.see,
                "fingerprint": first.fingerprint,
                "detail_ref": first.detail_ref,
                "what": first.what[:300],
                "why": "The full refusal and suggested edit are stored in detail_ref.",
            }
            summarized_first = True
        elif lock is not None and lock["first"] is not None:
            lock["first"] = None
        else:
            raise ValueError("fixed-size check result metadata exceeds the reply bound")
