"""Defect: the checkout-local reviewer invokes Codex when a commit opts out."""

from __future__ import annotations

import importlib
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest


@pytest.mark.parametrize(
    ("switch", "message", "dispatch"),
    [
        ("off", "Update a command", False),
        ("on", "Update a command\n\nSecond-pass: skip\n", False),
        ("on", "Update a command", True),
    ],
)
def test_direct_review(
    monkeypatch: pytest.MonkeyPatch, switch: str, message: str, dispatch: bool
) -> None:
    hooks = Path(__file__).resolve().parents[2] / "tools/hooks"
    monkeypatch.syspath_prepend(str(hooks))
    review = importlib.import_module("direct_review")
    sha = "f" * 40
    git = Mock(side_effect=[sha, message])
    launch = Mock(return_value=Mock(returncode=0))
    monkeypatch.setenv("DEV_SECOND_PASS", switch)
    monkeypatch.delenv("DEV_SECOND_PASS_CHILD", raising=False)
    monkeypatch.setattr(review.commit_owed, "git", git)
    monkeypatch.setattr(review.subprocess, "run", launch)
    monkeypatch.setattr(sys, "argv", ["direct_review.py", sha, "report.md"])
    assert review.main() == 0
    if dispatch:
        launch.assert_called_once()
        prompt = launch.call_args.kwargs["input"]
        assert sha in prompt
        assert (hooks / "review_criteria.md").read_text(encoding="utf-8") in prompt
    else:
        launch.assert_not_called()
    if switch == "off":
        git.assert_not_called()
