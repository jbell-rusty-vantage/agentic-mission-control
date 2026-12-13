"""A map result may be settled while the losing provider is still draining."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from tests.tables.scheduler.test_loop_controller import unit
from tests.tables.scheduler.test_scheduler_table import load_graph

from mission_control.domain.engine.expressions import CelExpressionEvaluator
from mission_control.domain.engine.scheduler.completion import is_run_closed
from mission_control.domain.engine.scheduler.decisions import Admit, Complete
from mission_control.domain.engine.scheduler.map_controller import member_rows
from mission_control.domain.engine.scheduler.scheduler import Scheduler
from mission_control.domain.engine.scheduler.state import (
    RunId,
    RunState,
    SavedOutput,
    SealedValues,
    SettlementView,
    TickInputs,
)


def fixture(version, reason, pending=True, width=200):
    graph = load_graph("two.json")
    template = graph.stages["a"]
    host = replace(
        template,
        address="fan",
        kind="map",
        children=("fan/work",),
        kind_fields={"complete_when": "first_accepted", "tolerate_failures": 1},
    )
    worker = replace(template, address="fan/work")
    graph = replace(graph, stages={"fan": host, "fan/work": worker}, order=("fan", "fan/work"))
    children = [
        replace(
            unit(f"fan/item:{key}/work", "fan/work", "accepted" if key == "a" else "cancelled"),
            parent="fan",
            pending=pending and key == "b",
            reason=None if key == "a" else reason,
        )
        for key in ("a", "b")
    ]
    parent = replace(
        unit("fan", "fan", "ready"),
        kind="map",
        attempt=0,
        expansion={
            "members": [
                {"key": key, "units": [row.address]}
                for key, row in zip(("a", "b"), children, strict=True)
            ]
        },
    )
    state = RunState(
        RunId(UUID(int=1)),
        "",
        "active",
        None,
        0,
        {u.address: u for u in (parent, *children)},
        {},
        {},
        {},
        (),
        (),
        (),
        (),
    )
    sealed = SealedValues(version, width, 180, 300, 100, "by_address", graph.hash)
    inp = TickInputs(datetime(2026, 1, 1, tzinfo=UTC), (), {"agent": 1}, sealed)
    return graph, state, inp


@pytest.mark.parametrize(
    ("version", "free", "expected"),
    [("scheduler@3", 0, 30), ("scheduler@4", 0, 3), ("scheduler@4", 1, 30)],
)
def test_only_idle_current_scopes_recheck_worker_capacity_early(version, free, expected):
    _, state, inp = fixture(version, "surplus")
    graph = load_graph("two.json")
    graph = replace(
        graph,
        stages={k: replace(graph.stages["a"], address=k) for k in ("a", "b")},
        order=("a", "b"),
        ceilings={},
    )
    rows = {k: replace(unit(k, k, "ready"), attempt=0) for k in graph.order}
    state = replace(state, units=rows)
    inp = replace(inp, free_slots={"agent": free})
    scheduler = Scheduler(CelExpressionEvaluator())
    planned = scheduler.step(graph, state, inp)
    assert planned.next_wake == inp.now + timedelta(seconds=expected)
    assert planned.view.units["b"].wait_reason == "worker_capacity"
    assert sum(isinstance(d, Admit) for d in planned.decisions) == free
    assert scheduler.step(graph, state, inp) == planned


@pytest.mark.parametrize(
    ("version", "reason", "width", "admitted"),
    [
        ("scheduler@3", "surplus", 200, False),
        ("scheduler@3", "deadline", 200, False),
        ("scheduler@4", "surplus", 200, True),
        ("scheduler@4", "deadline", 200, True),
        ("scheduler@4", "stop", 200, False),
        ("scheduler@4", "surplus", 1, False),
    ],
)
def test_fenced_results_leave_the_run_open(version, reason, width, admitted):
    graph, state, inp = fixture(version, reason, width=width)
    step = Scheduler(CelExpressionEvaluator()).step(graph, state, inp)
    assert any(isinstance(d, Admit) and d.address == "fan" for d in step.decisions) == admitted
    assert step.view.units["fan/item:b/work"].pending
    assert not is_run_closed(step.view)
    assert not any(isinstance(d, Complete) for d in step.decisions)
    if admitted:
        result = member_rows(state.units["fan"], step.view, fenced_cancellations=True)
        assert result[1] == {
            "key": "b",
            "reason": reason,
            "status": "cancelled" if reason == "surplus" else "timed_out",
        }


def test_late_success_cannot_replace_the_cancelled_slot():
    graph, state, inp = fixture("scheduler@4", "surplus")
    address = "fan/item:b/work"
    finished = {**state.units, "fan": replace(state.units["fan"], status="accepted", attempt=1)}
    scheduler = Scheduler(CelExpressionEvaluator())
    before = scheduler.step(graph, replace(state, units=finished), inp)
    assert not is_run_closed(before.view)
    stale = SavedOutput("report", "sha256:" + "b" * 64, 4, "text/plain", {}, "late", 1)
    late = SettlementView(address, 1, "complete", (stale,), "sha256:" + "a" * 64)
    after = scheduler.step(graph, replace(state, units=finished, settlements=(late,)), inp)
    assert is_run_closed(after.view)
    assert after.view.units[address].status == "cancelled" and not after.view.accepted_heads
    assert member_rows(finished["fan"], after.view) == member_rows(
        finished["fan"], before.view, fenced_cancellations=True
    )
