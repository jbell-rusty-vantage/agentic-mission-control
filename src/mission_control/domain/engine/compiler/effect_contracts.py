"""Check that an effect's promised output can be produced by its sealed target."""

from collections.abc import Mapping, Sequence
from typing import ClassVar, Literal

from mission_control.domain.engine.compiler.accepted_names import find_item
from mission_control.domain.engine.compiler.compile_types import (
    CodeEntry,
    CompileWorld,
    ResolvedGraph,
)
from mission_control.domain.engine.compiler.findings import DraftFinding, Remedy
from mission_control.domain.engine.compiler.manifest_pointer import join
from mission_control.domain.engine.compiler.manifest_types import Ref

EFFECT_RESULT_INVALID = CodeEntry(
    "EFFECT_RESULT_INVALID",
    "refusal",
    "12-kinds-of-stage",
    ("outputs",),
    "fixable",
    False,
    "An effect stage promises an output its target cannot produce.",
    "Declare a receipt output on an effect item with a receipt result.",
)


class EffectContract:
    owner = EFFECT_RESULT_INVALID.owner
    name = "effect_contract"
    phase: ClassVar[Literal["compile"]] = "compile"
    codes = (EFFECT_RESULT_INVALID.code,)

    def lookup_keys(self, document: Mapping[str, object], world: CompileWorld) -> Sequence[str]:
        return ()

    def run(self, graph: ResolvedGraph, world: CompileWorld) -> Sequence[DraftFinding]:
        findings = []
        for stage in graph.stages.values():
            if stage.decl.kind != "effect":
                continue
            ref = stage.decl.kind_fields.get("effect")
            item = find_item(world, Ref(ref)) if isinstance(ref, str) else None
            if item is None:
                continue
            for index, output in enumerate(stage.decl.outputs):
                contract = stage.outputs.outputs.get(output.name)
                if (
                    contract
                    and not contract.standard
                    and (contract.form != "receipt" or item.body.get("result") != "receipt")
                ):
                    findings.append(
                        DraftFinding(
                            EFFECT_RESULT_INVALID.code,
                            "outputs",
                            join(stage.where, "outputs", index),
                            output.name,
                            EFFECT_RESULT_INVALID.meaning,
                            Remedy(EFFECT_RESULT_INVALID.what_to_change),
                        )
                    )
        return findings
