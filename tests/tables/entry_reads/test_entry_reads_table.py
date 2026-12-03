"""07 §18.4, the page cut respects characters and never splits its first line."""

from pathlib import Path

import pytest
import yaml

from mission_control.application.record.entry_reads import CutLines, cut_lines

CASES = yaml.safe_load((Path(__file__).parent / "cases/pages.yaml").read_bytes())


@pytest.mark.parametrize("case", CASES, ids=[case["name"] for case in CASES])
def test_cut_lines(case):
    assert cut_lines(case["lines"], case["budget"]) == CutLines(
        tuple(case["kept"]), case["left_out"], case["over_budget"]
    )
