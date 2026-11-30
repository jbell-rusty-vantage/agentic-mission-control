"""The one runner of the planted violations (specification 02, sections 7.3, 18.2 and 18.4).

Every rule of every enforcer has one folder, `tests/enforcers/<enforcer>/<rule>/`, holding a planted
violation that breaks that rule and no other, and `expected.txt`, the one line the enforcer must
print. The runner runs `tools/quality/<enforcer>.py --root` on each and fails unless it exits 1 and
prints that line and no other. It skips nothing.

A planted violation is one of:
- a tree: the files the rule reads, at their paths; with `step.txt`, the step passed as `--step`;
- two trees, `base/` and `head/`, for a rule that compares two states: the runner makes a repository
  with two commits, the first tagged `step-0` and passed as `--base`.

The folders of an enforcer that needs the stack (`contract`) are walked by 02's acceptance file, not
here.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PLANTED = Path(__file__).resolve().parent
ENFORCERS = ROOT / "tools" / "quality"
NEEDS_THE_STACK = {"contract"}
CONTROL_FILES = {"expected.txt", "step.txt"}

sys.path.insert(0, str(ENFORCERS))
from _enforcer import list_enforcers  # noqa: E402 (the enforcers' folder is not a package)


def read_rules(enforcer: str) -> list[str]:
    done = subprocess.run(
        [sys.executable, "-X", "utf8", str(ENFORCERS / f"{enforcer}.py"), "--rules"],
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout.split()


def list_planted() -> list[tuple[str, str]]:
    return [
        (enforcer, rule)
        for enforcer in list_enforcers()
        if enforcer not in NEEDS_THE_STACK
        for rule in read_rules(enforcer)
    ]


def git(repo: Path, *args: str) -> str:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "planted",
        "GIT_AUTHOR_EMAIL": "planted@example.invalid",
        "GIT_COMMITTER_NAME": "planted",
        "GIT_COMMITTER_EMAIL": "planted@example.invalid",
    }
    done = subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, env=env, check=True
    )
    return done.stdout.strip()


def copy_tree(source: Path, target: Path) -> None:
    for path in source.rglob("*"):
        relative = path.relative_to(source)
        if path.is_file() and not (len(relative.parts) == 1 and path.name in CONTROL_FILES):
            (target / relative).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target / relative)


def make_two_commits(folder: Path, root: Path) -> str:
    """A repository: `base/` committed and tagged step-0, then `head/`. Returns the base's hash."""
    root.mkdir()
    git(root, "init", "--quiet", "--initial-branch=main")
    copy_tree(folder / "base", root)
    git(root, "add", "--all")
    git(root, "commit", "--quiet", "--message", "base")
    git(root, "tag", "step-0")
    base = git(root, "rev-parse", "HEAD")
    for path in root.iterdir():
        if path.name != ".git":
            shutil.rmtree(path) if path.is_dir() else path.unlink()
    copy_tree(folder / "head", root)
    git(root, "add", "--all")
    git(root, "commit", "--quiet", "--message", "head")
    return base


@pytest.mark.parametrize(("enforcer", "rule"), list_planted(), ids=str)
def test_planted_violation_fires(enforcer: str, rule: str, tmp_path: Path) -> None:
    folder = PLANTED / enforcer / rule
    assert folder.is_dir(), f"the rule {enforcer}.{rule} has no planted violation at {folder}"
    expected = (folder / "expected.txt").read_text(encoding="utf-8").strip()
    root = tmp_path / "root"
    command = [sys.executable, "-X", "utf8", str(ENFORCERS / f"{enforcer}.py"), "--root", str(root)]
    if (folder / "base").is_dir() and (folder / "head").is_dir():
        command += ["--base", make_two_commits(folder, root)]
    else:
        root.mkdir()
        copy_tree(folder, root)
    if (folder / "step.txt").is_file():
        command += ["--step", (folder / "step.txt").read_text(encoding="utf-8").strip()]
    done = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", check=False)
    assert done.returncode == 1, f"exit {done.returncode}, not 1\n{done.stdout}{done.stderr}"
    assert done.stdout.splitlines() == [expected], done.stdout + done.stderr


def test_every_planted_folder_names_a_rule() -> None:
    """A folder of `tests/enforcers/` that no rule names is a planted violation nothing runs."""
    known = set(list_planted())
    folders = {
        (enforcer.name, rule.name)
        for enforcer in PLANTED.iterdir()
        if enforcer.is_dir() and enforcer.name not in NEEDS_THE_STACK | {"__pycache__"}
        for rule in enforcer.iterdir()
        if rule.is_dir() and rule.name != "__pycache__"
    }
    assert folders <= known, f"planted folders that name no rule: {sorted(folders - known)}"
