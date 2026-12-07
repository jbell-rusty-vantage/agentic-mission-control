"""Compare the sealed hook sequence and its record with each authored case."""

import json
from pathlib import Path

import pytest

from mission_control.domain.agents.agent_configuration import ConfigHook
from mission_control.domain.agents.hook_rules import HookDefect, HookSubject, run_hooks
from mission_control.domain.agents.lifecycle_events import matches
from mission_control.domain.engine.canonical_json import encode_value


@pytest.mark.parametrize(
    "path", sorted(Path(__file__).with_name("cases").glob("*.yaml")), ids=lambda p: p.stem
)
def test_hook_rule(path: Path) -> None:
    case = json.loads(path.read_text(encoding="utf-8"))
    if "pattern" in case:
        assert matches(case["pattern"], case["subject"]) is case["expected"]
        return
    hooks = [ConfigHook(**(case["defaults"] | settings)) for settings in case["hooks"]]
    subject = HookSubject(**case["at"])
    if "defect" in case:
        with pytest.raises(HookDefect) as fault:
            run_hooks(hooks, subject)
        assert fault.value.args == (case["defect"],)
        return
    assert encode_value(run_hooks(hooks, subject)) == case["expected"]
    assert subject.arguments == json.loads(path.read_text(encoding="utf-8"))["at"]["arguments"]
