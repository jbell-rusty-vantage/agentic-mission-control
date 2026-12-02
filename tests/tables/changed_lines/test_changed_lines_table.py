"""04 A3. The stored plan covers section order, each changed line and every stage's new refs."""

import json
from pathlib import Path

import pytest

from mission_control.domain.engine.canonical_json import encode_value
from mission_control.domain.launch.plan_rendering import changed_lines, decode_plan, render_plan
from mission_control.domain.launch.run_configuration import canonical_bytes, decode_configuration

CASES = Path(__file__).with_name("cases")


@pytest.mark.parametrize(
    "path", sorted(CASES.glob("*/*.json")), ids=lambda path: f"{path.parent.name}.{path.stem}"
)
def test_case(path: Path) -> None:
    case = json.loads(path.read_bytes())
    new = decode_configuration(json.dumps(case["new"]).encode())
    old = decode_configuration(json.dumps(case["previous"]).encode()) if case["previous"] else None
    assert encode_value(changed_lines(new, old)) == case["expect"]["changed"]
    plan = render_plan(new, old, tuple(case["order"]))
    assert encode_value(plan) == case["expect"]
    assert decode_plan(canonical_bytes(plan)) == plan
