"""04, A6. Use the same clock values at and around the lapse as the SQL parity walk."""

import json
from datetime import datetime
from pathlib import Path

import pytest

from mission_control.domain.launch.approval_states import effective_state, lapse_reason

CASES = Path(__file__).with_name("cases")


@pytest.mark.parametrize(
    "path", sorted(CASES.glob("*/*.json")), ids=lambda path: f"{path.parent.name}.{path.stem}"
)
def test_case(path: Path) -> None:
    case = json.loads(path.read_bytes())
    assert (
        effective_state(
            case["kind"],
            case["stored"],
            datetime.fromisoformat(case["lapses_at"]),
            datetime.fromisoformat(case["now"]),
        )
        == case["expect"]
    )
    if case["lapse_reason"] is not None:
        assert lapse_reason(case["stored"]) == case["lapse_reason"]
