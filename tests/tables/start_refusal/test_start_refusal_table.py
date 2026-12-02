"""04, A5 step 3f. These cases also drive the SQL parity walk (AC-12)."""

import json
from datetime import datetime
from pathlib import Path
from uuid import UUID

import pytest

from mission_control.domain.launch.approval_states import start_refusal
from mission_control.domain.launch.launch_types import ApprovalFacts, ApprovalId

CASES = Path(__file__).with_name("cases")


@pytest.mark.parametrize(
    "path", sorted(CASES.glob("*/*.json")), ids=lambda path: f"{path.parent.name}.{path.stem}"
)
def test_case(path: Path) -> None:
    case = json.loads(path.read_bytes())
    given = case["approval"]
    facts = (
        None
        if given is None
        else ApprovalFacts(
            ApprovalId(UUID(given["approval_id"])),
            given["stored_state"],
            datetime.fromisoformat(given["lapses_at"]),
            given["configuration_hash"],
            given["answer"],
        )
    )
    refusal = start_refusal(facts, case["run_hash"], datetime.fromisoformat(case["now"]))
    assert (list(refusal) if refusal is not None else None) == case["expect"]
