"""Feature parameters and middleware names against the closed release catalog."""

import json
from pathlib import Path

import pytest

from mission_control.domain.agents.provider_features import (
    PROVIDER_FEATURES,
    check_params,
    middleware_name,
)


@pytest.mark.parametrize(
    "path", sorted(Path(__file__).with_name("cases").glob("*.yaml")), ids=lambda p: p.stem
)
def test_feature(path: Path) -> None:
    case = json.loads(path.read_text())
    spec = PROVIDER_FEATURES["deep_agents"][case["key"]]
    assert (check_params(spec, case["params"]) is None) == case["valid"]
    if case["valid"]:
        assert middleware_name(spec, case["params"]) == case["name"]
        assert list(spec.tools) == case["tools"]
