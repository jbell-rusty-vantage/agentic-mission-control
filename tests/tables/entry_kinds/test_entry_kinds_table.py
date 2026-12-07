"""The session record's entry key and payload cases (07 Â§18.4)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from mission_control.domain.engine.canonical_json import Hash
from mission_control.domain.record.entry_kinds import (
    ENTRY_KINDS,
    Content,
    EntryShapeError,
    StoredBody,
    check_payload,
    key_text,
)

ROOT = Path(__file__).parent
CASES = sorted((ROOT / "cases").glob("*/*.json"))
BODIES = {
    "none": None,
    "content": Content(b"sample", "text/plain"),
    "stored": StoredBody(Hash("sha256:" + "a" * 64), 6, "text/plain"),
}


@pytest.mark.parametrize("path", CASES, ids=lambda p: f"{p.parent.name}/{p.stem}")
def test_entry_kinds(path: Path) -> None:
    case = json.loads(path.read_bytes())
    if path.parent.name == "key_text":
        fn, args, kwargs = key_text, (case["kind"], tuple(case["key"])), {}
    else:
        valid = json.loads((ROOT / "payloads.json").read_bytes())
        phase = case.get("phase", "open")
        facts = dict(valid.get(case["kind"], {}).get(phase, {}))
        if "remove" in case:
            del facts[case["remove"]]
        facts.update(case.get("set", {}))
        for field, size in case.get("repeat_string", {}).items():
            facts[field] = "Ã©" * size
        if "gap_keys" in case:
            count, chars = case["gap_keys"]
            facts["gap"] = ["x" * chars] * count
            facts["gap_count"] = count
        kwargs = {"filled_in": case.get("filled_in", False)}
        if "open_facts" in case:
            kwargs["open_facts"] = case["open_facts"]
        fn, args = check_payload, (case["kind"], phase, facts, BODIES[case["body"]])
    if "error" in case:
        with pytest.raises(EntryShapeError) as caught:
            fn(*args, **kwargs)
        assert caught.value.reason == case["error"]
    else:
        assert fn(*args, **kwargs) == case.get("expected")


def test_registry() -> None:
    expected = json.loads((ROOT / "kinds.json").read_bytes())
    assert {name: kind.built for name, kind in ENTRY_KINDS.items()} == expected
    assert len({kind.family for kind in ENTRY_KINDS.values()}) == 9
    assert all(kind.version == 1 for kind in ENTRY_KINDS.values())
    assert {
        (kind.kind, fact.name)
        for kind in ENTRY_KINDS.values()
        for fact in kind.facts
        if not fact.exact
    } == {("hook_ran", "subject"), ("hook_ran", "reason")}
