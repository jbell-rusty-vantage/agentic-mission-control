"""Read addresses accepted and refused by the recorder."""

import json
from pathlib import Path

import pytest

from mission_control.domain.record.entry_address import parse_read_address

CASES = sorted((Path(__file__).parent / "cases").glob("*.yaml"))


@pytest.mark.parametrize("path", CASES, ids=lambda path: path.stem)
def test_entry_address(path: Path) -> None:
    case = json.loads(path.read_bytes())
    parsed = parse_read_address(case["address"])
    assert ([parsed.address, parsed.entry] if parsed else None) == case["expected"]
