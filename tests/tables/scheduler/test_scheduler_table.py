"""Defect: a change to fold, activation or admission order changes a sealed run on replay.
05 Â§18.4. The GraphIR is the product of 03's committed fixture. Every case supplies
the loaded rows and its independently written decisions in their exact order.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime
from functools import cache
from pathlib import Path
from uuid import UUID

import pytest

from mission_control.domain.engine.canonical_json import decode_value, encode_value, write_canonical
from mission_control.domain.engine.compiler.compile_types import GraphIR
from mission_control.domain.engine.engine_errors import NotBuilt, SchedulerVersionUnserved
from mission_control.domain.engine.expressions import CelExpressionEvaluator
from mission_control.domain.engine.scheduler.decisions import Complete, Decide, Step
from mission_control.domain.engine.scheduler.scheduler import Scheduler
from mission_control.domain.engine.scheduler.state import (
    AcceptedHeadView,
    ConditionView,
    RunId,
    RunState,
    SealedValues,
    SettlementView,
    TickInputs,
    UnitView,
)

HERE = Path(__file__).resolve().parent


@cache
def load_graph(file: str) -> GraphIR:
    return decode_value(GraphIR, json.loads((HERE / "graphs" / file).read_bytes()))


def _state(data: dict) -> RunState:
    units = {}
    for address, unit in data["units"].items():
        mark = unit["last_mark_at"]
        units[address] = UnitView(
            **{**unit, "last_mark_at": datetime.fromisoformat(mark) if mark else None}
        )
    edges = {(e["upstream"], e["consumer"], e["form"]): e["outcome"] for e in data["edge_outcomes"]}
    heads = {(h["address"], h["output"]): AcceptedHeadView(**h) for h in data["accepted_heads"]}
    return RunState(
        **{
            **data,
            "run_id": RunId(UUID(data["run_id"])),
            "units": units,
            "edge_outcomes": edges,
            "accepted_heads": heads,
            "conditions": tuple(ConditionView(**c) for c in data["conditions"]),
            "settlements": tuple(decode_value(SettlementView, r) for r in data["settlements"]),
        }
    )


def _reply(step: Step) -> bytes:
    return write_canonical(
        {
            "decisions": encode_value(step.decisions),
            "next_wake": encode_value(step.next_wake),
            "end": step.end,
            "more": step.more,
        }
    )


def _inputs(data: dict) -> TickInputs:
    return TickInputs(
        datetime.fromisoformat(data["now"]),
        tuple(data["woke"]),
        data["free_slots"],
        SealedValues(**data["sealed"]),
    )


def _argument_size(decisions: object, more: bool, inp: TickInputs) -> int:
    return len(
        write_canonical(
            {
                "scheduler": inp.sealed.scheduler,
                "decisions": decisions,
                "next_wake": None,
                "more": more,
                "silence_bound_s": inp.sealed.silence_bound_s,
            }
        )
    )


@pytest.mark.parametrize(
    ("padding", "before", "after"),
    [
        (82, 262_140, 262_215),
        (86, 262_144, 262_219),
        (87, 262_145, 262_220),
    ],
)
def test_terminal_settlements_at_size_bound(padding: int, before: int, after: int) -> None:
    case = json.loads((HERE / "cases/slots/one_admit_still_fits.json").read_bytes())
    state = case["state"]
    # This last unit already finished. Only the mandatory settlements and Complete remain.
    state["units"]["u200"].update(status="accepted", attempt=1)
    state["settlements"][0]["outputs"][0]["media_type"] += "x" * padding
    observations = case["expected"]["decisions"][:-1]
    observations[0]["accepted"][0]["media_type"] += "x" * padding
    inp = _inputs(case["inputs"])
    assert _argument_size(observations, True, inp) == before

    step = Scheduler(CelExpressionEvaluator()).step(load_graph(case["graph"]), _state(state), inp)
    assert encode_value(step.decisions[:-1]) == observations
    assert step.decisions[-1] == Complete("completed", True, "closed")
    assert (step.end, step.more, step.next_wake) == ("completed", False, None)
    assert _argument_size(encode_value(step.decisions), step.more, inp) == after


def test_oversized_fail_fast_completes_with_a_listed_attempt_pending() -> None:
    case = json.loads((HERE / "cases/slots/one_admit_still_fits.json").read_bytes())
    state = case["state"]
    # One additional settlement trips fail-fast while another listed attempt is still outstanding.
    for address in ("u060", "u200"):
        state["units"][address] = {
            **state["units"]["u000"],
            "address": address,
            "stage": address,
            "pending": True,
            "holds_slot": True,
        }
    state["settlements"].append(
        {**state["settlements"][0], "address": "u060", "settlement": "incomplete", "outputs": []}
    )
    graph = load_graph(case["graph"])
    stages = {**graph.stages, "u060": replace(graph.stages["u060"], on_reject="fail")}
    graph = replace(graph, stages=stages, fail_fast=True)
    inp = _inputs(case["inputs"])
    step = Scheduler(CelExpressionEvaluator()).step(graph, _state(state), inp)

    assert encode_value(step.decisions[:-3]) == case["expected"]["decisions"][:-1]
    rejected, cancelled, complete = step.decisions[-3:]
    assert isinstance(rejected, Decide) and (rejected.address, rejected.status) == (
        "u060",
        "rejected",
    )
    assert isinstance(cancelled, Decide) and (cancelled.address, cancelled.reason) == (
        "u200",
        "fail_fast",
    )
    assert step.view.units["u200"].pending
    assert complete == Complete("failed", False, "fail_fast")
    assert (step.end, step.more, step.next_wake) == ("failed", False, None)
    assert _argument_size(encode_value(step.decisions), step.more, inp) > 262_144


@pytest.mark.parametrize("path", sorted((HERE / "cases").rglob("*.json")), ids=lambda p: p.stem)
def test_scheduler_table(path: Path) -> None:
    case = json.loads(path.read_bytes())
    graph = load_graph(case["graph"])
    if "graph_patch" in case:
        graph = replace(graph, **case["graph_patch"])
    if "stage_kind" in case:
        stages = dict(graph.stages)
        for address, kind in case["stage_kind"].items():
            stages[address] = replace(stages[address], kind=kind)
        graph = replace(graph, stages=stages)
    state = _state(case["state"])
    inp = _inputs(case["inputs"])
    scheduler = Scheduler(CelExpressionEvaluator())
    if "error" in case:
        error, argument = case["error"]
        with pytest.raises(
            {"NotBuilt": NotBuilt, "SchedulerVersionUnserved": SchedulerVersionUnserved}[error]
        ) as raised:
            scheduler.step(graph, state, inp)
        assert raised.value.args == (argument,)
        return
    first_bytes = None
    before = repr(state)
    for _ in range(2):
        step = scheduler.step(graph, state, inp)
        assert _reply(step) == write_canonical(case["expected"])
        full_step = write_canonical(encode_value(step))
        if first_bytes is None:
            first_bytes = full_step
        assert full_step == first_bytes
        assert repr(state) == before
