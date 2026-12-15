"""Defect: the settings or lifecycle documentation disagrees with code or SQL."""

import re
from pathlib import Path
from typing import get_args

from mission_control.application.edge.settings_schema import FORMS, MAY_BE_ABSENT, READS
from mission_control.domain.engine.scheduler.state import RunResult, RunStatus, UnitStatus
from mission_control.domain.launch.launch_types import ApprovalState

ROOT = Path(__file__).resolve().parents[2]


def test_every_process_setting_names_its_readers_and_presence_rule() -> None:
    page = (ROOT / "docs/ENVIRONMENT.md").read_text(encoding="utf-8")
    rows = re.findall(r"^\| `(MC_\w+)` \| ([^|]+) \| (\w+) \|", page, re.MULTILINE)
    assert len(rows) == len(FORMS)
    assert {key for key, _, _ in rows} == set(FORMS) == set().union(*READS.values())
    for key, readers, presence in rows:
        assert set(readers.split(", ")) == {role for role, names in READS.items() if key in names}
        assert presence == ("optional" if key in MAY_BE_ABSENT else "required")


def test_lifecycle_terms_match_the_scheduler_and_contract() -> None:
    page = (ROOT / "docs/VOCABULARY.md").read_text(encoding="utf-8")
    tables = ROOT / "packages/mission-control-db-contract/tables"

    def terms(label: str) -> set[str]:
        row = next(line for line in page.splitlines() if line.startswith(f"| {label} |"))
        return set(re.findall(r"`(\w+)`", row))

    def choices(table: str, field: str) -> set[str]:
        sql = (tables / f"{table}.sql").read_text(encoding="utf-8")
        group = re.search(rf"\b{field} IN \(([^)]+)\)", sql)
        assert group is not None
        return set(re.findall(r"'(\w+)'", group[1]))

    assert terms("Run status") == set(get_args(RunStatus)) == choices("run", "status")
    assert terms("Run result") == set(get_args(RunResult)) == choices("run", "result")
    assert terms("Unit status") == set(get_args(UnitStatus)) == choices("unit", "status")
    once, standing = terms("One-start approval"), terms("Standing approval")
    assert once | standing == set(get_args(ApprovalState))
    assert once == choices("approval", "kind = 'one_start' AND state")
    assert standing == choices("approval", "kind = 'standing' AND state")
