"""The one runner of the import plan's table of cases (U20).

Each case is one file of `cases/`, named for the behaviour it earns, with a `group`, what is given,
and what is expected. The runner builds what the case gives and compares; it never computes an
expected value.

The groups:

- `plan`: `skills` (each `{id, version, files, unreadable?}`), `collection`, `production`; then
  `planned` (each `{ref, files, hash?, code?, reason?, body?}`; `body` is the planned document's
  body, when the item is ready to put).
- `request_id`: `request_id` and `ref`; then `item_request_id`.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from mission_control.domain.catalog.import_plan import (
    MAX_REQUEST_ID,
    OfferedSkill,
    item_request_id,
    plan_skills,
)

Case = dict[str, Any]
CASES = Path(__file__).resolve().parent / "cases"
REQUEST_ID_CHARS = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._:-")


def read_case(path: Path) -> Case:
    case: Case = yaml.safe_load(path.read_text(encoding="utf-8"))
    return case


@pytest.mark.parametrize("path", sorted(CASES.glob("*.yaml")), ids=lambda path: path.stem)
def test_import_plan_case(path: Path) -> None:
    case = read_case(path)
    if case["group"] == "plan":
        skills = [
            OfferedSkill(
                id=skill["id"],
                version=skill["version"],
                files=skill["files"],
                unreadable=skill.get("unreadable"),
            )
            for skill in case["skills"]
        ]
        planned = plan_skills(skills, case["collection"], case.get("production", False))
        assert len(planned) == len(case["planned"])
        for item, expected in zip(planned, case["planned"], strict=True):
            assert item.ref == expected["ref"]
            assert item.files == expected["files"]
            assert item.code == expected.get("code")
            assert item.reason == expected.get("reason")
            assert item.hash == expected.get("hash")
            if "body" in expected:
                assert item.document is not None
                assert json.loads(item.document)["body"] == expected["body"]
            else:
                assert item.document is None
    else:
        given = item_request_id(case["request_id"], case["ref"])
        assert given == case["item_request_id"]
        assert len(given) <= MAX_REQUEST_ID and set(given) <= REQUEST_ID_CHARS
        assert item_request_id(case["request_id"], case["ref"]) == given  # the same on a repeat
