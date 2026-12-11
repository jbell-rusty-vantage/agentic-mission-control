"""Judge a workflow stage against every provider with the compiler's own cell rule.

WorkflowHandlers calls StageFit. The service reads the world, compiles the manifest, and uses
the provider table and shared reply cutter to build the fit reply.
"""

from dataclasses import dataclass, replace

from mission_control.application.bounded_reply import TrimStep, trim_until_fits
from mission_control.application.ports.world_port import WorldPort
from mission_control.application.refusals import RefusalFactory
from mission_control.application.workflow.workflow_surface import FitLine, FitReply
from mission_control.domain.catalog.component_discovery import discoverable, stamp
from mission_control.domain.engine.canonical_json import hash_bytes
from mission_control.domain.engine.compiler.compile_types import (
    CompileResult,
    CompileWorld,
    ResolvedStage,
)
from mission_control.domain.engine.compiler.compiler import Compiler
from mission_control.domain.engine.compiler.manifest_types import Ref, drop_version
from mission_control.domain.search.provider_table import ProviderTable
from mission_control.domain.surface.edge_types import CallContext, Refused
from mission_control.domain.surface.registry_json import canonical_json
from mission_control.domain.surface.surface_generator import to_json

FIT_REPLY_CHARS = 2000  # 06 A7: a fit reply sits beside the draft in an agent's context.


@dataclass(frozen=True, kw_only=True)
class StageFit:
    """Judge one draft stage against every provider with the compiler's own findings.

    A partial stage returns its findings directly. A whole stage is judged by check_stage_cells
    for each visible provider. The reply is cut to FIT_REPLY_CHARS.

    Used by: WorkflowHandlers.workflow_fit.
    Calls: WorldPort, Compiler, ProviderTable, RefusalFactory, fit_lines_to_reply.
    Spec: 06 A7; 03 §18.5.
    """

    world: WorldPort
    compiler: Compiler
    table: ProviderTable
    refusals: RefusalFactory

    async def fit(
        self, call: CallContext, manifest: bytes, stage_pointer: str, stamp: str | None
    ) -> FitReply:
        """Judge the stage at stage_pointer against every visible provider.

        Args:
            call: The caller whose catalog view to use.
            manifest: The workflow draft.
            stage_pointer: The stage's pointer in the manifest.
            stamp: The expected catalog stamp, if supplied by the caller.

        Returns:
            The partial stage's findings or the provider judgments, within the reply bound.

        Raises:
            Refused: The stamp changed, compilation had no resolved draft, or the stage is absent.
            WorldUnavailable: The catalog could not be read at one generation.
        """
        world = await self.world.for_draft(
            manifest, call.tenant, call.catalog_viewer, providers="all"
        )
        current = self._stamp(call, world)
        self._check_stamp(stamp, current)
        compiled = self.compiler.compile(manifest, world, "draft")
        stage = self._find_stage(compiled, manifest, stage_pointer)
        if not stage.whole:
            return _findings_for_partial_stage(
                compiled, stage, world.provider_table.version, current
            )
        lines = self._judge_each_provider(call, stage, world)
        return fit_lines_to_reply(lines, world.provider_table.version, current)

    def _stamp(self, call: CallContext, world: CompileWorld) -> str:
        return stamp(
            str(call.tenant),
            str(call.actor_chain[-1].principal),
            str(call.catalog_viewer),
            world.read_at.release,
            world.read_at.provider_table_version,
            world.read_at.catalog_generation,
        )

    def _check_stamp(self, expected: str | None, current: str) -> None:
        if expected is not None and expected != current:
            raise Refused(self.refusals.make("CATALOG_STAMP_CHANGED", where="/stamp"))

    def _find_stage(
        self, compiled: CompileResult, manifest: bytes, stage_pointer: str
    ) -> ResolvedStage:
        if compiled.resolved is None:
            raise Refused(*compiled.refusals)
        stage = next(
            (stage for stage in compiled.resolved.stages.values() if stage.where == stage_pointer),
            None,
        )
        if stage is None:
            raise Refused(
                self.refusals.make(
                    "STAGE_NOT_FOUND",
                    where="stage",
                    document=hash_bytes(manifest),
                    why=stage_pointer,
                )
            )
        return stage

    def _judge_each_provider(
        self, call: CallContext, stage: ResolvedStage, world: CompileWorld
    ) -> list[FitLine]:
        if not stage.opens_session:
            return []
        lines: list[FitLine] = []
        for name in self.table.providers():
            row = self.table.row(name)
            assert row is not None
            ref = Ref(f"{name}@{row.pin}")
            if call.authority_reader.is_scoped and (
                world.catalog is None or not discoverable(world.catalog.items.get(ref))
            ):
                continue
            if not row.runnable:
                lines.append(
                    FitLine(provider=ref, outcome="not_runnable", refusals=(), warnings=())
                )
                continue
            if stage.provider is not None and drop_version(stage.provider) == name:
                ref = stage.provider
            judged = self.compiler.check_stage_cells(stage, ref, world)
            lines.append(
                FitLine(
                    provider=ref,
                    outcome="refused" if judged.refusals else "fits",
                    refusals=tuple(judged.refusals),
                    warnings=tuple(judged.warnings),
                )
            )
        return lines


def _canonical_characters(value: FitReply | FitLine) -> int:
    return len(canonical_json(to_json(value)).decode())


def _findings_for_partial_stage(
    result: CompileResult, stage: ResolvedStage, table_version: str, stamp: str
) -> FitReply:
    """Show this partial stage's findings in compiler order, adding each only while it fits."""
    assert result.resolved is not None
    stage_paths = {item.where for item in result.resolved.stages.values()}

    def about_stage(pointer: str) -> bool:
        """Find the nearest enclosing stage for a finding at this pointer."""
        while pointer and pointer not in stage_paths:
            pointer = pointer.rpartition("/")[0]
        return pointer == stage.where

    refusals = [finding for finding in result.refusals if about_stage(finding.where)]
    open_items = [finding for finding in result.open_items if about_stage(finding.where)]
    reply = FitReply(
        lines=(),
        trimmed=0,
        table_version=table_version,
        stamp=stamp,
        omitted_refusals=len(refusals),
        omitted_open_items=len(open_items),
    )
    for refusal in refusals:
        candidate = replace(
            reply, refusals=(*reply.refusals, refusal), omitted_refusals=reply.omitted_refusals - 1
        )
        if _canonical_characters(candidate) > FIT_REPLY_CHARS:
            break
        reply = candidate
    for item in open_items:
        candidate = replace(
            reply,
            open_items=(*reply.open_items, item),
            omitted_open_items=reply.omitted_open_items - 1,
        )
        if _canonical_characters(candidate) > FIT_REPLY_CHARS:
            break
        reply = candidate
    return reply


@dataclass(kw_only=True)
class _FitDraft:
    """Cache the line lengths and remaining compaction candidates for the trim loop."""

    header: FitReply
    lines: list[FitLine]
    line_characters: list[int]
    content_characters: int
    with_findings: list[int]

    def measure(self) -> int:
        """Measure the whole reply in canonical JSON without re-encoding the lines."""
        # The header includes the brackets, so only the line bodies and separators are extra.
        return (
            _canonical_characters(self.header)
            + self.content_characters
            + max(0, len(self.lines) - 1)
        )

    def compact_line(self) -> None:
        """Remove the findings from the last eligible line."""
        index = self.with_findings.pop()
        compact = replace(self.lines[index], refusals=(), warnings=())
        self.lines[index] = compact
        characters = _canonical_characters(compact)
        self.content_characters -= self.line_characters[index] - characters
        self.line_characters[index] = characters
        self.header = replace(self.header, trimmed=self.header.trimmed + 1)

    def remove_line(self) -> None:
        """Drop the last line while preserving the longest fitting prefix."""
        self.lines.pop()
        self.content_characters -= self.line_characters.pop()
        self.header = replace(self.header, omitted_lines=self.header.omitted_lines + 1)


_TRIM_STEPS: tuple[TrimStep[_FitDraft], ...] = (
    TrimStep(
        "compact the last line that still has findings",
        lambda draft: bool(draft.with_findings),
        _FitDraft.compact_line,
    ),
    TrimStep("drop the last line", lambda draft: bool(draft.lines), _FitDraft.remove_line),
)


def fit_lines_to_reply(
    lines: list[FitLine], table_version: str, stamp: str | None = None
) -> FitReply:
    """Compact findings and then drop lines from the end to fit the reply limit.

    Args:
        lines: Provider judgments, compacted and shortened in place.
        table_version: The version of the provider table used to judge the stage.
        stamp: The catalog stamp at which the stage was judged.

    Returns:
        The bounded provider judgments, or the header alone if it exceeds the limit.
    """
    line_characters = [_canonical_characters(line) for line in lines]
    draft = _FitDraft(
        header=FitReply(lines=(), trimmed=0, table_version=table_version, stamp=stamp),
        lines=lines,
        line_characters=line_characters,
        content_characters=sum(line_characters),
        with_findings=[index for index, line in enumerate(lines) if line.refusals or line.warnings],
    )
    trim_until_fits(draft, _FitDraft.measure, FIT_REPLY_CHARS, _TRIM_STEPS)
    return replace(draft.header, lines=tuple(draft.lines))
