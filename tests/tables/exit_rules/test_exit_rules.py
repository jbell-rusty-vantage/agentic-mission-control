"""The exit's decision, case by case (10, 7.1 and A1; 18.4's table `exit_rules`)."""

import json
from pathlib import Path

import pytest

from mission_control.domain.sandbox.exit_rules import (
    ExitRules,
    add_headers,
    exit_public,
    judge_exit,
    needs_interception,
)
from mission_control.domain.sandbox.sandbox_rules import SecretGrant


def build_rules(case: dict) -> ExitRules:
    rules = case["rules"]
    return ExitRules(
        sandbox="mc-" + "0" * 32,
        hosts=tuple(rules.get("hosts", ())),
        secrets=tuple(SecretGrant(**g) for g in rules.get("secrets", ())),
        own_hosts=tuple(rules.get("own_hosts", ())),
        ceiling=tuple(rules.get("ceiling", ("*",))),
        own_addresses=tuple(rules.get("own_addresses", ())),
        fixtures=tuple(tuple(p) for p in rules.get("fixtures", ())),
    )


@pytest.mark.parametrize(
    "path", sorted(Path(__file__).with_name("cases").glob("*.yaml")), ids=lambda p: p.stem
)
def test_exit_rule(path: Path) -> None:
    case = json.loads(path.read_text(encoding="utf-8"))
    if "public" in case:
        assert exit_public(case["public"]) is case["expected"]
        return
    rules = build_rules(case)
    if "opened" in case:
        opened = {k: (v[0], tuple(v[1])) for k, v in case["opened"].items()}
        got = add_headers(rules.secrets, case["host"], opened)
        assert [list(pair) for pair in got] == case["expected"]
        return
    decision = judge_exit(rules, case["host"], case.get("addresses", ()), case.get("tls", True))
    expected = case["expected"]
    assert decision.allow is expected["allow"]
    assert decision.refusal == expected.get("refusal")
    assert [g.name for g in decision.add] == expected.get("add", [])
    if "intercept" in expected:
        assert needs_interception(rules, case["host"]) is expected["intercept"]
