"""Defect: a missing output or policy declaration changes the disposition of a settled attempt."""

import json
from dataclasses import replace
from pathlib import Path

import pytest

from mission_control.domain.engine.canonical_json import decode_value, encode_value, write_canonical
from mission_control.domain.engine.compiler.compile_types import GraphIR
from mission_control.domain.engine.scheduler.failure_policy import apply_failure_policy
from mission_control.domain.engine.scheduler.state import SettlementView, UnitView

HERE = Path(__file__).resolve().parent


@pytest.mark.parametrize("path", sorted((HERE / "cases").rglob("*.json")), ids=lambda p: p.stem)
def test_failure_policy_table(path: Path) -> None:
    case = json.loads(path.read_bytes())
    graph = decode_value(
        GraphIR, json.loads((HERE.parent / "scheduler/graphs/f1.json").read_bytes())
    )
    stage = replace(graph.stages["scan_deep"], on_reject=case["on_reject"], on_fail=case["on_fail"])
    unit = UnitView(**case["unit"])
    result = decode_value(SettlementView, case["settlement"])
    decision, hit = apply_failure_policy(stage, unit, result, case["fail_fast"])
    assert write_canonical(encode_value(decision)) == write_canonical(case["expected"])
    assert hit is case["hit"]
