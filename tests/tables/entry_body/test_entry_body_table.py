"""Body placement and excerpt boundaries on the stored bytes."""

import json
from pathlib import Path

import pytest

from mission_control.domain.record import redaction
from mission_control.domain.record.entry_body import decide_body, is_text
from mission_control.domain.record.entry_types import Content
from mission_control.domain.record.redaction import load_redaction_patterns

PATTERNS = load_redaction_patterns(Path(redaction.__file__).with_name("redaction_patterns.toml"))

CASES = sorted((Path(__file__).parent / "cases").glob("*.yaml"))


@pytest.mark.parametrize("path", CASES, ids=lambda path: path.stem)
def test_entry_body(path: Path) -> None:
    case = json.loads(path.read_bytes())
    data = (case["unit"] * case["repeat"] + case["suffix"]).encode()
    if case["invalid_utf8"]:
        data = bytes([195])
    prepared = decide_body(Content(data, case["media_type"]), PATTERNS)
    assert {
        "is_text": is_text(case["media_type"], data),
        "hash": prepared.hash,
        "size": prepared.size,
        "inline": prepared.inline,
        "excerpt": prepared.excerpt,
    } == case["expected"]
