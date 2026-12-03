"""The table of the first pass after a commit, `tools/hooks/commit_owed.py` (FV-D183, FV-D186; the
issue MCB-6, "The two passes after a commit, completed").

Each case of `cases/` is a small repository: `base` (path -> text) committed first, then `change`
(path -> text, or null to delete; `rename: {old: new}`) committed with `message`, or a merge when
`merge: true`. The runner classifies the second commit and compares what it owes with `owed`: null
for nothing owed, or the fields it names, each compared whole. No case reads the real ledger:
`classify` is called, and nothing is written.
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
CASES = sorted((Path(__file__).resolve().parent / "cases").glob("*.yaml"))
HOOK = ROOT / "tools" / "hooks" / "commit_owed.py"
SPEC = importlib.util.spec_from_file_location("commit_owed", HOOK)
assert SPEC is not None and SPEC.loader is not None
OWED = importlib.util.module_from_spec(SPEC)
sys.modules["commit_owed"] = OWED  # its dataclasses look their module up while it loads
SPEC.loader.exec_module(OWED)


def git(repo: Path, *args: str) -> str:
    env = {
        **{k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
        "GIT_AUTHOR_NAME": "table",
        "GIT_AUTHOR_EMAIL": "table@example.invalid",
        "GIT_COMMITTER_NAME": "table",
        "GIT_COMMITTER_EMAIL": "table@example.invalid",
        "DEV_SECOND_PASS": "on",
    }
    command = ["git", "-c", "commit.gpgsign=false", "-C", str(repo), *args]
    done = subprocess.run(command, capture_output=True, text=True, env=env, check=True)
    return done.stdout.strip()


def write(repo: Path, files: dict[str, str | None]) -> None:
    for path, text in files.items():
        target = repo / path
        if text is None:
            target.unlink()
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="\n")


def make_repository(case: dict[str, Any], repo: Path) -> None:
    repo.mkdir()
    git(repo, "init", "--quiet", "--initial-branch=main")
    write(repo, case["base"])
    git(repo, "add", "--all")
    git(repo, "commit", "--quiet", "--no-verify", "--message", "base")
    if case.get("merge"):
        git(repo, "switch", "--quiet", "--create", "side")
        write(repo, case.get("change") or {})
        git(repo, "add", "--all")
        git(repo, "commit", "--quiet", "--no-verify", "--message", "side")
        git(repo, "switch", "--quiet", "main")
        write(repo, {"main.txt": "main\n"})
        git(repo, "add", "--all")
        git(repo, "commit", "--quiet", "--no-verify", "--message", "main")
        message = case["message"]
        git(repo, "merge", "--quiet", "--no-ff", "--no-verify", "--message", message, "side")
        return
    for old, new in (case.get("rename") or {}).items():
        git(repo, "mv", old, new)
    write(repo, case.get("change") or {})
    git(repo, "add", "--all")
    git(repo, "commit", "--quiet", "--no-verify", "--message", case["message"])


@pytest.mark.parametrize("path", CASES, ids=lambda p: p.stem)
def test_commit_owed_table(path: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    case = yaml.safe_load(path.read_text(encoding="utf-8"))
    repo = tmp_path / "repo"
    make_repository(case, repo)
    monkeypatch.setenv("DEV_SECOND_PASS", "on")
    owed = OWED.classify(repo, "HEAD")
    expected = case["owed"]
    if expected is None:
        assert owed is None
        return
    assert owed is not None
    for key, value in expected.items():
        assert getattr(owed, key) == value, key
