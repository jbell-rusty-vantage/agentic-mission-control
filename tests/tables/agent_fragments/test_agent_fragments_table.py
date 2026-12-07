"""The exact-ref authority bound and ordered hook drops of 08, section 18.4."""

from pathlib import Path

import pytest
import yaml

from mission_control.domain.agents.agent_fragments import CapabilitiesSetting, HooksSetting


@pytest.mark.parametrize(
    "path", sorted((Path(__file__).parent / "cases").glob("*.yaml")), ids=lambda p: p.stem
)
def test_setting(path):
    case = yaml.safe_load(path.read_bytes())
    if "inherited" in case:
        assert CapabilitiesSetting().narrows(case["nearer"], case["inherited"]) is case["expected"]
    else:
        items, dropped = HooksSetting().merge(case["items"], case["dropped"], case["nearer"])
        assert (items, dropped) == (case["expected"], case["expected_drops"])
