"""Judge a draft stage against each provider with the compiler's own cell rule (06, A7)."""

from dataclasses import dataclass, replace
from typing import Literal

from mission_control.application.authoring.authoring_operations import operation_refusal
from mission_control.application.authoring.world_reader import WorldReader, WorldUnavailable
from mission_control.domain.catalog.component_discovery import discoverable, stamp
from mission_control.domain.engine.canonical_json import hash_bytes
from mission_control.domain.engine.compiler.compile_types import CompileResult, ResolvedStage
from mission_control.domain.engine.compiler.compiler import Compiler
from mission_control.domain.engine.compiler.findings import (
    OpenItem,
    Refusal,
    Warning,  # noqa: A004 (03's name)
)
from mission_control.domain.engine.compiler.manifest_types import Ref, drop_version
from mission_control.domain.search.provider_table import ProviderTable
from mission_control.domain.surface.edge_types import CallContext, Handler, OperationEntry
from mission_control.domain.surface.operation_registry import canonical_json
from mission_control.domain.surface.surface_generator import to_json


@dataclass(frozen=True)
class FitRequest:
    manifest: bytes
    stage: str
    stamp: str | None = None


@dataclass(frozen=True)
class FitLine:
    provider: Ref
    outcome: Literal["fits", "refused", "not_runnable"]
    refusals: tuple[Refusal, ...]
    warnings: tuple[Warning, ...]


@dataclass(frozen=True)
class FitReply:
    lines: tuple[FitLine, ...]
    trimmed: int
    table_version: str
    refusals: tuple[Refusal, ...] = ()
    open_items: tuple[OpenItem, ...] = ()
    omitted_refusals: int = 0
    omitted_open_items: int = 0
    omitted_lines: int = 0
    stamp: str | None = None


def _size(reply: FitReply) -> int:
    return len(canonical_json(to_json(reply)).decode())


def _partial(
    result: CompileResult, stage: ResolvedStage, version: str, identity: str | None = None
) -> FitReply:
    """A partial stage returns its compiler findings unchanged, in compiler order."""
    assert result.resolved is not None
    stage_paths = {item.where for item in result.resolved.stages.values()}

    def about_stage(pointer: str) -> bool:
        while pointer and pointer not in stage_paths:
            pointer = pointer.rpartition("/")[0]
        return pointer == stage.where

    refusals = [f for f in result.refusals if about_stage(f.where)]
    opens = [f for f in result.open_items if about_stage(f.where)]
    reply = FitReply(
        (),
        0,
        version,
        stamp=identity,
        omitted_refusals=len(refusals),
        omitted_open_items=len(opens),
    )
    for refusal in refusals:
        candidate = replace(
            reply, refusals=(*reply.refusals, refusal), omitted_refusals=reply.omitted_refusals - 1
        )
        if _size(candidate) > 2000:
            break
        reply = candidate
    for item in opens:
        candidate = replace(
            reply,
            open_items=(*reply.open_items, item),
            omitted_open_items=reply.omitted_open_items - 1,
        )
        if _size(candidate) > 2000:
            break
        reply = candidate
    return reply


def _bounded(lines: list[FitLine], version: str, identity: str | None = None) -> FitReply:
    header = FitReply((), 0, version, stamp=identity)
    sizes = [len(canonical_json(to_json(line)).decode()) for line in lines]
    content_size = sum(sizes)

    def fits() -> bool:
        # The header already counts both brackets; only line bodies and commas are extra.
        return _size(header) + content_size + max(0, len(lines) - 1) <= 2000

    for i in reversed(range(len(lines))):
        if fits():
            break
        if lines[i].refusals or lines[i].warnings:
            lines[i] = replace(lines[i], refusals=(), warnings=())
            compact = len(canonical_json(to_json(lines[i])).decode())
            content_size -= sizes[i] - compact
            sizes[i] = compact
            header = replace(header, trimmed=header.trimmed + 1)
    while lines and not fits():
        lines.pop()
        content_size -= sizes.pop()
        header = replace(header, omitted_lines=header.omitted_lines + 1)
    return replace(header, lines=tuple(lines))


def make_fit(world_reader: WorldReader, compiler: Compiler, table: ProviderTable) -> Handler:
    async def fit(
        call: CallContext, request: FitRequest
    ) -> FitReply | Refusal | tuple[Refusal, ...]:
        try:
            world = await world_reader.for_draft(
                request.manifest,
                call.tenant,
                call.catalog_principal,
                providers="all",
            )
        except WorldUnavailable as error:
            return operation_refusal(compiler.registries, "WORLD_UNAVAILABLE", error.reason)
        identity = stamp(
            str(call.tenant),
            str(call.actor_chain[-1].principal),
            str(call.catalog_principal),
            world.read_at.release,
            world.read_at.provider_table_version,
            world.read_at.catalog_generation,
        )
        if request.stamp is not None and request.stamp != identity:
            return operation_refusal(
                compiler.registries,
                "CATALOG_STAMP_CHANGED",
                where="/stamp",
            )
        result = compiler.compile(request.manifest, world, "draft")
        if result.resolved is None:
            return tuple(result.refusals)
        stage = next((s for s in result.resolved.stages.values() if s.where == request.stage), None)
        if stage is None:
            return operation_refusal(
                compiler.registries,
                "STAGE_NOT_FOUND",
                where="stage",
                document=hash_bytes(request.manifest),
                why=request.stage,
            )
        if not stage.whole:
            return _partial(result, stage, world.provider_table.version, identity)
        lines: list[FitLine] = []
        if stage.opens_session:
            for name in table.providers():
                row = table.row(name)
                assert row is not None
                ref = Ref(f"{name}@{row.pin}")
                if call.authority.get("grant") == "scoped" and (
                    world.catalog is None or not discoverable(world.catalog.items.get(ref))
                ):
                    continue
                if not row.runnable:
                    lines.append(FitLine(ref, "not_runnable", (), ()))
                    continue
                if stage.provider is not None and drop_version(stage.provider) == name:
                    ref = stage.provider
                judged = compiler.check_stage_cells(stage, ref, world)
                lines.append(
                    FitLine(
                        ref,
                        "refused" if judged.refusals else "fits",
                        tuple(judged.refusals),
                        tuple(judged.warnings),
                    )
                )
        return _bounded(lines, world.provider_table.version, identity)

    return fit


def fit_entry(
    world_reader: WorldReader, compiler: Compiler, table: ProviderTable
) -> OperationEntry:
    return fit_operation(make_fit(world_reader, compiler, table))


def fit_operation(handler: Handler) -> OperationEntry:
    return OperationEntry(
        "fit",
        "read",
        frozenset({"person", "agent"}),
        False,
        ("mc.mission-compose-launch",),
        "Provider table",
        FitRequest,
        FitReply,
        "Judge one stage of a draft against every provider, with the refusals compile would give "
        "on each.",
        "find_and_author",
        frozenset({"api", "mcp", "cli"}),
        "manifest",
        handler,
    )
