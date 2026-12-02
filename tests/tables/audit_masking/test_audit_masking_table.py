"""04, 18.4. Compare masked audit fields to the complete recorded values."""

import json
from pathlib import Path

import pytest

from mission_control.domain.launch.audit_masking import mask_inputs

CASES = Path(__file__).with_name("cases")


@pytest.mark.parametrize(
    "path", sorted(CASES.glob("*/*.json")), ids=lambda path: f"{path.parent.name}.{path.stem}"
)
def test_case(path: Path) -> None:
    case = json.loads(path.read_bytes())
    document = case.get("document")
    assert (
        mask_inputs(
            case["fields"],
            case.get("document_field"),
            document.encode() if document is not None else None,
        )
        == case["expect"]
    )
