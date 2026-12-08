"""A loop must decide from one round's exact revision, facts and applicable fences."""

from dataclasses import replace
from uuid import UUID

import pytest
from tests.tables.scheduler.test_scheduler_table import load_graph

from mission_control.domain.engine.canonical_json import hash_bytes
from mission_control.domain.engine.expressions import CelExpressionEvaluator, CelProgram, FactTypes
from mission_control.domain.engine.scheduler.decisions import Decide, Iterate
from mission_control.domain.engine.scheduler.loop_carry import carried_inputs
from mission_control.domain.engine.scheduler.loop_controller import advance_loop
from mission_control.domain.engine.scheduler.state import (
    AcceptedHeadView,
    RunId,
    RunState,
    UnitView,
)


def unit(address, stage, status):
    return UnitView(
        address,
        stage,
        "agent",
        status,
        False,
        1,
        None,
        None,
        None,
        None,
        None,
        False,
        False,
        True,
        True,
        None,
    )


def setup_loop(policy, cap):
    original = load_graph("two.json")
    template = original.stages["a"]
    program = CelExpressionEvaluator().compile(
        "verify.accepted", FactTypes({"verify.accepted": "boolean"})
    )
    assert isinstance(program, CelProgram)
    outputs = [{"output": "report", "from": "write.report"}]
    fields = {
        "until": "verify.accepted",
        "max_iterations": cap,
        "on_exhausted": policy,
        "patience": 3,
        "score_fact": "verify.score",
        "progress_fact": "verify.progress",
        "exports": outputs,
        "carry": outputs,
    }
    stage = replace(
        template,
        address="reports",
        kind="loop",
        kind_fields=fields,
        children=("reports/write", "reports/verify"),
        programs={"/reports/until": program},
    )
    contract = replace(template.outputs[0], form="text", name="report")
    stages = {
        **original.stages,
        "reports": stage,
        "reports/write": replace(template, address="reports/write", outputs=(contract,)),
        "reports/verify": replace(template, address="reports/verify"),
    }
    host = replace(unit("reports", "reports", "ready"), kind="loop", attempt=0)
    state = RunState(
        RunId(UUID(int=1)), "", "active", None, 0, {"reports": host}, {}, {}, {}, (), (), (), ()
    )
    return stage, host, replace(original, stages=stages), state


def settle(state, opened, accepted, score=60):
    units = dict(state.units)
    units["reports"] = replace(units["reports"], expansion=opened.expansion)
    for member in opened.units:
        units[member.address] = replace(
            unit(member.address, member.stage, "accepted"), parent="reports"
        )
    writer, judge = opened.units
    revision = f"r{opened.iteration}"
    head = AcceptedHeadView(
        writer.address,
        "report",
        hash_bytes(revision.encode()),
        len(revision),
        "text/plain",
        revision,
        1,
    )
    return replace(
        state,
        units=units,
        accepted_heads={**state.accepted_heads, (writer.address, "report"): head},
        scoped_facts={
            **state.scoped_facts,
            judge.address: {"accepted": accepted, "score": score, "progress": False},
        },
    )


def test_next_round_uses_selected_revision_even_when_digest_and_status_change():
    loop, host, graph, state = setup_loop("hold", 4)
    first = advance_loop(loop, host, graph, state)
    assert isinstance(first, Iterate) and first.expansion["carry"] == {}
    state = settle(state, first, False)
    second = advance_loop(loop, state.units["reports"], graph, state)
    assert second.expansion["reason"] == "continue"
    assert second.expansion["carry"]["report"]["revision_id"] == "r1"
    state = settle(state, second, True, 70)
    carried = carried_inputs(state)["@carry:reports/iter:2/write:report"].selected
    assert (carried.unit, carried.revision_id) == ("reports/iter:1/write", "r1")
    winner = advance_loop(loop, state.units["reports"], graph, state)
    assert winner.expansion["winner"] == 2 and not winner.units
    assert [entry["exports"]["report"]["revision_id"] for entry in winner.expansion["history"]] == [
        "r1",
        "r2",
    ]
    assert winner == advance_loop(loop, state.units["reports"], graph, state)


@pytest.mark.parametrize(
    ("policy", "cap", "reason", "winner"),
    [
        ("hold", 2, "max_iterations", None),
        ("reject", 8, "patience", None),
        ("accept_best", 2, "max_iterations", 1),
    ],
)
def test_exhaustion_selects_only_eligible_round_and_preserves_earliest_tie(
    policy, cap, reason, winner
):
    loop, host, graph, state = setup_loop(policy, cap)
    move = advance_loop(loop, host, graph, state)
    while isinstance(move, Iterate) and move.units:
        state = settle(state, move, False)
        move = advance_loop(loop, state.units["reports"], graph, state)
    if winner:
        assert move.expansion["winner"] == winner and move.expansion["reason"] == reason
    else:
        assert isinstance(move, Decide) and move.witness["reason"] == reason
        assert move.held == (policy == "hold")
        assert len(move.witness["history"]) == min(cap, 4)


@pytest.mark.parametrize("fence", ["authority_breach", "hard_budget"])
def test_fence_precedes_a_passing_settled_round(fence):
    loop, host, graph, state = setup_loop("accept_best", 1)
    first = advance_loop(loop, host, graph, state)
    state = settle(state, first, True)
    fenced = replace(state.units["reports"], expansion={**first.expansion, fence: True})
    move = advance_loop(loop, fenced, graph, state)
    assert isinstance(move, Decide) and move.held and move.witness["reason"] == fence
