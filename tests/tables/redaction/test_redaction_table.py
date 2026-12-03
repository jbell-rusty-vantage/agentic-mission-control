"""Pattern ordering, file failures and exact fact fields."""

import json
from pathlib import Path

import pytest

from mission_control.domain.record import redaction
from mission_control.domain.record.redaction import (
    RedactionFileError,
    load_redaction_patterns,
    redact,
    redact_facts,
)

PATTERNS = load_redaction_patterns(Path(redaction.__file__).with_name("redaction_patterns.toml"))

CASES = sorted((Path(__file__).parent / "cases").glob("*.yaml"))


@pytest.mark.parametrize("path", CASES, ids=lambda path: path.stem)
def test_redaction(path: Path, tmp_path: Path) -> None:
    case = json.loads(path.read_bytes())
    if case["fn"] == "redact":
        assert redact(case["text"], PATTERNS) == case["expected"]
    elif case["fn"] == "pem":
        label = case["label"]
        lines = [f"-----BEGIN {label}-----", *case["body_lines"]]
        if case["closed"]:
            lines.append(f"-----END {label}-----")
        text = "\n".join(lines)
        assert redact(text, PATTERNS) == (text if case["expected"] is None else case["expected"])
    elif case["fn"] == "facts":
        assert redact_facts(case["kind"], case["facts"], PATTERNS) == case["expected"]
    elif "error" in case:
        path = tmp_path / "patterns.toml"
        if case["source"] is not None:
            path.write_text(case["source"], encoding="utf8")
        with pytest.raises(RedactionFileError) as caught:
            load_redaction_patterns(path)
        assert caught.value.reason == case["error"]
    else:
        assert [p.name for p in PATTERNS.patterns] == case["expected"]
