"""Forecast the sealed inline input line using chapter 11's per-binding token estimate."""

from collections.abc import Mapping, Sequence
from typing import ClassVar, Literal

from mission_control.domain.engine.compiler.compile_types import (
    CodeEntry,
    CompileWorld,
    ResolvedGraph,
)
from mission_control.domain.engine.compiler.findings import DraftFinding, Remedy
from mission_control.domain.engine.compiler.manifest_pointer import join
from mission_control.domain.engine.compiler.registry.registered_check import StaticFragment

INLINE = CodeEntry(
    "INLINE_OVER_BUDGET",
    "refusal",
    "11-context-provision",
    ("line", "window"),
    "fixable",
    False,
    "Inline promises must fit the input budget.",
    "Increase the line or deliver the input as a file or reference.",
)
RUN_MONEY = StaticFragment(
    "15-commands-points-and-fork",
    "workflow_environment",
    {
        "properties": {
            "budget": {
                "type": "object",
                "required": ["scope", "money"],
                "additionalProperties": False,
                "properties": {
                    "scope": {"const": "run"},
                    "stored_bytes": {
                        "type": "object",
                        "required": ["maximum"],
                        "additionalProperties": False,
                        "properties": {
                            "maximum": {"type": "integer", "minimum": 1},
                            "warn": {"type": "integer", "minimum": 0},
                        },
                    },
                    "money": {
                        "type": "object",
                        "required": ["currency", "maximum"],
                        "additionalProperties": False,
                        "properties": {
                            "currency": {"const": "USD"},
                            "maximum": {
                                "type": "string",
                                "pattern": r"^(0|[1-9][0-9]{0,10})(\.[0-9]{1,6})?$",
                            },
                        },
                    },
                },
            }
        }
    },
)

LIMIT = {"type": "integer", "minimum": 0}
CONTEXT = StaticFragment(
    "11-context-provision",
    "stage",
    {
        "properties": {
            "memory": {
                "type": "object",
                "additionalProperties": False,
                "properties": {"handoff": {"enum": ["own", "none"]}},
            },
            "context": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "working_window": {"type": "integer", "minimum": 1000},
                    "mode": {"enum": ["compact", "relay"]},
                    "offload_size": {"type": "integer", "minimum": 1000},
                    "budget": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {"inputs_inline": LIMIT, "memory": LIMIT},
                    },
                },
            },
        }
    },
)


class InputBudget:
    name = "input_budget"
    owner = "11-context-provision"
    phase: ClassVar[Literal["compile"]] = "compile"
    codes = (INLINE.code,)

    def lookup_keys(self, document: Mapping[str, object], world: CompileWorld) -> Sequence[str]:
        return ()

    def run(self, graph: ResolvedGraph, world: CompileWorld) -> Sequence[DraftFinding]:
        findings = []
        for stage in graph.stages.values():
            context = stage.decl.kind_fields.get("context")
            budget = context.get("budget") if isinstance(context, dict) else None
            limit = budget.get("inputs_inline") if isinstance(budget, dict) else None
            if not stage.whole or not isinstance(limit, int):
                continue
            tokens = 0
            for need in stage.needs:
                placements = stage.placements.get(need.binding, ())
                if need.binding_form == "collect":
                    placements = tuple(placements) * len(need.sources)
                sizes = [
                    source.promise.max_bytes
                    for source, placement in zip(need.sources, placements, strict=False)
                    if placement in {"inline", "both"}
                    and source.promise
                    and source.promise.max_bytes is not None
                ]
                promised = sum(sizes) if need.binding_form == "collect" else max(sizes, default=0)
                tokens += (promised + 3) // 4
            if tokens > limit:
                findings.append(
                    DraftFinding(
                        INLINE.code,
                        "line",
                        join(stage.where, "context", "budget", "inputs_inline"),
                        f"The inline inputs forecast {tokens} tokens against a budget of {limit}.",
                        INLINE.meaning,
                        Remedy(INLINE.what_to_change),
                    )
                )
        return findings
