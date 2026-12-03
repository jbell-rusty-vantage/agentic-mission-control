"""06's compiler checks. Compile and fit both judge these cells through the same rule."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import ClassVar, Literal

from mission_control.domain.engine.compiler.compile_types import (
    CodeEntry,
    CompileWorld,
    ProviderCells,
    ResolvedStage,
)
from mission_control.domain.engine.compiler.contracts.contract_resolver import read_cell
from mission_control.domain.engine.compiler.findings import DraftFinding
from mission_control.domain.engine.compiler.manifest_types import JsonPointer
from mission_control.domain.engine.compiler.stage_cells import judge_cell


@dataclass(frozen=True)
class SessionCellCheck:
    name: str
    cell: str
    need: str
    owner: ClassVar[str] = "06-provider-port-and-deep-agents-adapter"
    phase: ClassVar[Literal["cells"]] = "cells"
    codes: ClassVar = ("GUARANTEE_ABSENT", "CELL_NOT_QUALIFIED", "CELL_NOT_STABLE")

    def lookup_keys(self, document: Mapping[str, object], world: CompileWorld) -> Sequence[str]:
        return ()

    def run(
        self, stage: ResolvedStage, cells: ProviderCells, where: JsonPointer, world: CompileWorld
    ) -> Sequence[DraftFinding]:
        if not stage.opens_session:
            return ()
        finding = judge_cell(
            read_cell(cells, self.cell),
            where,
            stage.address,
            cells.provider,
            self.need,
            stage.where,
        )
        return () if finding is None else (finding,)


SESSION_CELLS = SessionCellCheck(
    "session_cells", "resume_session", "resume its session after a lost worker"
)
PROVIDER_MAPPER = SessionCellCheck("provider_mapper", "session_log", "record its session")
PROVIDER_CODES = (
    CodeEntry(
        "SCRIPTED_MODEL_REFUSED",
        "refusal",
        "Provider adapter",
        (),
        "fixable",
        False,
        "This installation is marked for production and does not run a scripted model.",
        "Name a model of the model list that is not scripted.",
    ),
    CodeEntry(
        "STAGE_NOT_FOUND",
        "refusal",
        "Provider table",
        (),
        "fixable",
        False,
        "The pointer names no stage of the draft.",
        "Give a manifest pointer to one stage of the draft, such as `/workflow/stages/<key>`.",
    ),
    CodeEntry(
        "PROVIDER_TABLE_MISMATCH",
        "refusal",
        "Provider table",
        (),
        "needs_person",
        False,
        "The catalog and the Provider table disagree about a provider.",
        "Ship the provider's catalog item at the table's pin, with the row's `runnable`.",
    ),
    CodeEntry(
        "PROVIDER_TABLE_INVALID",
        "refusal",
        "Provider table",
        ("unknown_value", "unknown_key", "not_read_level", "wrong_type"),
        "needs_person",
        False,
        "A file of the Provider table holds a value, a key or a type its format does not allow.",
        "Correct the named key of the named file, in a release.",
    ),
)
