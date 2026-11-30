"""Pass 10, `edges_and_cells` (03, A5): `check_stage_cells` for each whole stage that has a
provider, against that provider; the edges of each need, with no cells, for a whole stage that has
none (a kind with no agent session, or no resolved provider). Its findings mark nothing (A1)."""

from __future__ import annotations

from mission_control.domain.engine.compiler.compile_state import Compilation
from mission_control.domain.engine.compiler.compile_types import EdgeConsumer
from mission_control.domain.engine.compiler.stage_cells import (
    StageJudgement,
    judge_needs,
    judge_stage,
    provider_pointer,
)


def check_edges_and_cells(state: Compilation) -> None:
    for planned in state.list_whole_stages():
        stage = state.resolved_stage(planned)
        if stage.opens_session and stage.provider is not None:
            judged = judge_stage(
                state.resolver,
                stage,
                stage.provider,
                state.read_world(),
                state.inline_limit(planned),
                state.registries,
                lambda _p, _w: None,  # step 0 never fires in a compile (A5)
            )
        else:
            judged = StageJudgement()
            consumer = EdgeConsumer(
                stage.address,
                stage.decl.kind,
                None,
                state.inline_limit(planned),
                provider_pointer(stage),
                stage.where,
            )
            judge_needs(state.resolver, stage.needs, consumer, judged)
        for draft in judged.drafts:
            state.add(draft, step=10, subject=stage.address)
        planned.placements = {k: tuple(v) for k, v in judged.placements.items()}
