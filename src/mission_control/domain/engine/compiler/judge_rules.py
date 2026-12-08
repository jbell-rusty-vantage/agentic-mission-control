"""Compile independent judge configuration against the sealed catalog and visible producer graph."""

from collections.abc import Mapping, Sequence
from typing import ClassVar, Literal

from mission_control.domain.engine.compiler.accepted_names import find_item
from mission_control.domain.engine.compiler.compile_types import (
    Address,
    CodeEntry,
    CompileWorld,
    ResolvedGraph,
    ResolvedStage,
)
from mission_control.domain.engine.compiler.findings import DraftFinding, Remedy
from mission_control.domain.engine.compiler.manifest_pointer import join
from mission_control.domain.engine.compiler.manifest_types import Ref

JUDGE_INVALID = CodeEntry(
    "JUDGE_INVALID",
    "refusal",
    "14-human-review-and-holds",
    ("rubric", "isolation", "model"),
    "fixable",
    False,
    "A judge requires a pinned rubric, independently bound evidence and an independent model.",
    "Bind the reviewed subject explicitly and select a separate model vendor and family.",
)


def _model(stage: ResolvedStage, world: CompileWorld) -> tuple[str, str]:
    model = stage.environment.values.get("model")
    row = find_item(world, Ref(str(model.value))) if model else None
    if row is None:
        return "", ""
    body = row.body
    return str(body.get("vendor") or body.get("base_url") or ""), str(
        body.get("family") or body.get("model") or ""
    )


def _evidence_sources(graph: ResolvedGraph, stage: ResolvedStage) -> set[Address]:
    sources = {edge.source for edge in graph.edges if edge.target == stage.address}
    fields = stage.decl.kind_fields
    if stage.decl.kind == "map":
        # An aggregate derives from both its enumerator and its body results.
        sources.update(a for a in graph.stages if a.rpartition("/")[0] == stage.address)
        over = fields.get("over")
        if isinstance(over, str):
            prefix, separator, _ = stage.address.rpartition("/")
            producer = Address(prefix + separator + over.partition(".")[0])
            if producer in graph.stages:
                sources.add(producer)
    return sources


class JudgeRules:
    owner = JUDGE_INVALID.owner
    name = "judge_independence"
    phase: ClassVar[Literal["compile"]] = "compile"
    codes = ("JUDGE_INVALID",)

    def lookup_keys(self, document: Mapping[str, object], world: CompileWorld) -> Sequence[str]:
        return ()

    def run(self, graph: ResolvedGraph, world: CompileWorld) -> Sequence[DraftFinding]:
        findings = []
        for stage in graph.stages.values():
            fields = stage.decl.kind_fields
            if stage.decl.kind != "agent" or fields.get("role") != "judge":
                continue

            def refuse(
                reason: str, field: str, message: str, *, current: ResolvedStage = stage
            ) -> None:
                findings.append(
                    DraftFinding(
                        JUDGE_INVALID.code,
                        reason,
                        join(current.where, field),
                        message,
                        JUDGE_INVALID.meaning,
                        Remedy(JUDGE_INVALID.what_to_change),
                    )
                )

            if not fields.get("rubric"):
                refuse("rubric", "rubric", "Name the rubric for this assessment.")
            subject = next((n for n in stage.needs if n.binding == "subject"), None)
            parent = graph.stages.get(Address(stage.address.rpartition("/")[0]))
            member_subject = (
                parent is not None
                and parent.decl.kind == "map"
                and any(
                    b.name == "subject" and b.from_ == "item" and b.required is not False
                    for b in stage.decl.inputs
                )
            )
            if not member_subject and (not subject or not subject.required or not subject.sources):
                refuse("isolation", "inputs", "A judge requires a subject binding.")
            if (
                fields.get("workspace", "fresh") != "fresh"
                or fields.get("handoff_for")
                or any(
                    s.source in {"records", "navigation"}
                    or s.source.endswith((".trace", ".answers", ".notes"))
                    for n in stage.needs
                    for s in n.sources
                )
            ):
                refuse(
                    "isolation", "inputs", "A judge cannot see the producing session or transcript."
                )
            vendor, family = _model(stage, world)
            if not vendor or not family:
                refuse(
                    "model",
                    "environment",
                    "The judge model's vendor and family must be identifiable.",
                )
            # Follow reachable evidence producers; a reducer cannot launder a same-vendor producer.
            visited = set()
            pending = list(_evidence_sources(graph, stage))
            if member_subject and parent:
                # Only the source of this member's item precedes it, never its own output.
                pending.extend(
                    a
                    for a in _evidence_sources(graph, parent)
                    if not a.startswith(parent.address + "/")
                )
            while pending:
                source = pending.pop()
                if source in visited:
                    continue
                visited.add(source)
                producer = graph.stages[source]
                if producer.decl.kind == "agent" and not all(
                    a and b and a != b
                    for a, b in zip((vendor, family), _model(producer, world), strict=True)
                ):
                    refuse("model", "environment", f"The judge is not independent of {source}.")
                pending.extend(_evidence_sources(graph, producer))
        return findings
