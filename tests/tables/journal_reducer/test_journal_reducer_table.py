"""05 A8. Rebuild the complete projection. Composite row keys are arrays in the fixtures."""

import json
from collections.abc import Mapping
from pathlib import Path

import pytest

from mission_control.domain.engine.canonical_json import encode_value
from mission_control.domain.engine.journal_reducer import JournalRow, reduce

CASES = Path(__file__).with_name("cases")


def keyed_rows(values: Mapping[tuple[str, ...], object]) -> list[list[object]]:
    return [[*key, encode_value(values[key])] for key in sorted(values)]


@pytest.mark.parametrize(
    "path", sorted(CASES.glob("*/*.json")), ids=lambda path: f"{path.parent.name}.{path.stem}"
)
def test_case(path: Path) -> None:
    case = json.loads(path.read_bytes())
    rows = [JournalRow(**row) for row in case["rows"]]
    if "error" in case:
        with pytest.raises(
            {"KeyError": KeyError, "ValueError": ValueError}[case["error"]], match=case["address"]
        ):
            reduce(rows)
        return
    projection = reduce(rows)
    assert {
        "units": encode_value(projection.units),
        "edge_outcomes": keyed_rows(projection.edge_outcomes),
        "facts": keyed_rows(projection.facts),
        "accepted_heads": keyed_rows(projection.accepted_heads),
        "result": projection.result,
        "accepted": projection.accepted,
    } == case["expected"]
