"""The one runner of the start-up table (specification 01, section 18.4): the table of the Operation
dispatcher's `startup.py`.

Each case is one file of `cases/`, named for the behaviour it earns, with a `group`, what is given,
and what is expected. The runner builds what the case gives and compares; it never computes an
expected value. It needs no pool: that the real database answers, and that a login which cannot
reach it is named, is walked by AC-1 and AC-10.

The groups:

- `version`: `value`, `minimum`, `below` (each `<major>.<minor>.<patch>`) and `what`; then
  `refused: false`, or `code` and `why`.
- `settings`: `reader` and `environment` (the settings as a mapping); then `refusals`, a list of
  `{code, reason, what, why}` in order, empty when step 0 passes.
- `snapshot`: `own` and `shipped` (each `{release, registry_hash}`, `shipped` null at the release
  `dev`); then `refused: false`, or `code`.
- `logins`: `logins`, the table of 7.8 by process.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from mission_control.application.edge.settings_schema import PROCESS_LOGINS
from mission_control.application.edge.startup import (
    contract_range_refusal,
    settings_refusals,
    snapshot_refusal,
)
from mission_control.domain.surface.edge_types import Hash, RegistrySnapshot
from mission_control.release import CONTRACT_BELOW, CONTRACT_MIN

CASES = Path(__file__).resolve().parent / "cases"
Case = dict[str, Any]


def triple(text: str) -> tuple[int, int, int]:
    major, minor, patch = (int(part) for part in text.split("."))
    return major, minor, patch


def build_snapshot(given: dict[str, str] | None) -> RegistrySnapshot | None:
    if given is None:
        return None
    return RegistrySnapshot(
        release=given["release"], entries={}, codes={}, registry_hash=Hash(given["registry_hash"])
    )


def run_version(case: Case) -> None:
    minimum = triple(case["minimum"]) if "minimum" in case else CONTRACT_MIN
    below = triple(case["below"]) if "below" in case else CONTRACT_BELOW
    refused = contract_range_refusal(case["value"], case["what"], minimum, below)
    if case.get("refused") is False:
        assert refused is None
        return
    assert refused is not None
    assert refused.code == case["code"]
    assert refused.why == case["why"]
    assert refused.what.startswith(f"{case['what']}: ")


def run_settings(case: Case) -> None:
    environment = {key: str(value) for key, value in (case["environment"] or {}).items()}
    found = [
        {"code": r.code, "reason": r.reason, "what": r.what, "why": r.why}
        for r in settings_refusals(case["reader"], environment)
    ]
    assert found == case["refusals"]


def run_snapshot(case: Case) -> None:
    own = build_snapshot(case["own"])
    assert own is not None
    refused = snapshot_refusal(own, build_snapshot(case["shipped"]))
    if case.get("refused") is False:
        assert refused is None
        return
    assert refused is not None
    assert refused.code == case["code"]


def run_logins(case: Case) -> None:
    assert {process: list(logins) for process, logins in PROCESS_LOGINS.items()} == case["logins"]


RUNNERS = {
    "version": run_version,
    "settings": run_settings,
    "snapshot": run_snapshot,
    "logins": run_logins,
}


def list_cases() -> list[Any]:
    found = []
    for path in sorted(CASES.glob("*.yaml")):
        case = yaml.safe_load(path.read_text(encoding="utf-8"))
        found.append(pytest.param(case, id=f"{case['group']}:{path.stem}"))
    return found


@pytest.mark.parametrize("case", list_cases())
def test_startup_table(case: Case) -> None:
    RUNNERS[case["group"]](case)
