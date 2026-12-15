"""The one runner of the planted violations (specification 02, sections 7.3, 18.2 and 18.4).

Every rule of every enforcer that needs nothing has one folder,
`tests/enforcers/<enforcer>/<rule>/`, holding a planted violation that breaks that rule and no
other, and `expected.txt`, the one line the enforcer must print. The runner runs the enforcer
with `--root` on each, through `tools/quality/_launch.py`, and fails unless it exits 1 and prints
that line and no other. It skips nothing.

A planted violation is one of (18.4):
- a tree: the files the rule reads, at their paths; with `step.txt`, the step passed as `--step`;
- a tree committed by the runner, with `git.txt`: `commit` makes a repository of one commit (for
  `secrets.committed`, which reads tracked files);
- two trees, `base/` and `head/`, for a rule that compares two states: a repository with two
  commits, the first tagged `step-0` and passed as `--base`;
- a message file, `message.txt`, passed as `--message-file` (for `commits.trailers`).

A part of a plant named `_dot_<name>` is copied as `.<name>`: the repository never tracks a `.env`.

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
CONTROL_FILES = {"expected.txt", "step.txt", "git.txt", "message.txt"}

sys.path.append(str(ENFORCERS))  # after the standard library: see tools/quality/_launch.py
from _enforcer import (  # noqa: E402 (the enforcers' folder is not a package)
    NEEDS_THE_STACK,
    enforcer_command,
    list_enforcers,
)

# 7.3's table: the 42 rules that need nothing, by enforcer (`contract`'s need the stack). The
# enforcers' own `--rules` must give exactly these (AC-2; 02's build question 33 on its "41").
RULES_OF_7_3 = {
    "canon": ("name", "source"),
    "commits": ("trailers",),
    "directives": ("keys", "enforced", "waived", "guide", "count", "touched"),
    "documents": ("map",),
    # Not of 7.3: SD-173's rule, which John brought forward for MCB-9 and MCB-10 (2026-12-01).
    "execution_state": ("database", "files", "schema"),
    # Not of 7.3: MCB-16's feature maps name only what exists (AS-D64).
    "features": ("operation", "command", "path"),
    "doubles": ("prefix", "tests", "standin"),
    # Not of 7.3: the refactor's layer rules of an operation (U22).
    "imports": (
        "layer", "driver", "provider", "api", "workflow", "scheduler", "cel", "contract",
        "application", "surface", "handler", "handler_independence", "engine_door",
    ),
    "lint": ("ruff",),
    "names": ("unique", "retired", "pattern", "module", "test", "operations"),
    "secrets": ("committed",),
    "shells": ("function", "binder", "generated"),
    "sql": ("string", "setting"),
    "surfaces": ("parity", "ceilings", "reads"),
    "types": ("check",),
    "waiting": ("grown", "stale", "due"),
}  # fmt: skip


def read_rules(enforcer: str) -> list[str]:
    done = subprocess.run(
        enforcer_command(enforcer, "--rules"), capture_output=True, text=True, check=True
    )
    return done.stdout.split()


def list_planted() -> list[tuple[str, str]]:
    return [(enforcer, rule) for enforcer in list_enforcers() for rule in read_rules(enforcer)]


def run_git(repo: Path, *args: str) -> str:
    env = {
        # Without the repository variables a hook exports: a planted repository is its own.
        **{k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
        "GIT_AUTHOR_NAME": "planted",
        "GIT_AUTHOR_EMAIL": "planted@example.invalid",
        "GIT_COMMITTER_NAME": "planted",
        "GIT_COMMITTER_EMAIL": "planted@example.invalid",
    }
    done = subprocess.run(
        ["git", "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        env=env,
        check=True,
    )
    return done.stdout.strip()


def undot(relative: Path) -> Path:
    """A part named `_dot_<name>` is the tree's `.<name>`: no clone tracks a `.env` file or a
    folder `.generated/` (02's `secrets.committed`, John's standing rule), so the plant keeps
    another name."""
    return Path(*(f".{part[5:]}" if part.startswith("_dot_") else part for part in relative.parts))


def copy_tree(source: Path, target: Path) -> None:
    for path in source.rglob("*"):
        relative = path.relative_to(source)
        if path.is_file() and not (len(relative.parts) == 1 and path.name in CONTROL_FILES):
            (target / undot(relative)).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target / undot(relative))


def commit_all(root: Path, message: str) -> None:
    run_git(root, "add", "--all", "--force")
    run_git(root, "commit", "--quiet", "--allow-empty", "--message", message)


def make_two_commits(folder: Path, root: Path) -> str:
    """A repository: `base/` committed and tagged step-0, then `head/`. Returns the base's hash."""
    root.mkdir()
    run_git(root, "init", "--quiet", "--initial-branch=main")
    copy_tree(folder / "base", root)
    commit_all(root, "base")
    run_git(root, "tag", "step-0")
    base = run_git(root, "rev-parse", "HEAD")
    for path in root.iterdir():
        if path.name != ".git":
            shutil.rmtree(path) if path.is_dir() else path.unlink()
    copy_tree(folder / "head", root)
    commit_all(root, "head")
    return base


def make_committed(folder: Path, root: Path) -> None:
    root.mkdir()
    run_git(root, "init", "--quiet", "--initial-branch=main")
    copy_tree(folder, root)
    commit_all(root, "planted tree")


def test_merge_history_does_not_block_commit_checks(tmp_path: Path) -> None:
    root = tmp_path
    run_git(root, "init", "--quiet", "--initial-branch=main")
    commit_all(root, "base")
    run_git(root, "tag", "step-0")
    run_git(root, "switch", "--quiet", "--create", "side")
    (root / "side.txt").write_text("side\n", encoding="utf-8")
    commit_all(root, "side")
    run_git(root, "switch", "--quiet", "main")
    (root / "main.txt").write_text("main\n", encoding="utf-8")
    commit_all(root, "main")
    run_git(root, "merge", "--quiet", "--no-ff", "--message", "merge side", "side")
    command = enforcer_command("commits", "--root", str(root))
    done = subprocess.run(command, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stdout + done.stderr


@pytest.mark.parametrize(("enforcer", "rule"), list_planted(), ids=str)
def test_planted_violation_fires(enforcer: str, rule: str, tmp_path: Path) -> None:
    folder = PLANTED / enforcer / rule
    assert folder.is_dir(), f"the rule {enforcer}.{rule} has no planted violation at {folder}"
    expected = (folder / "expected.txt").read_text(encoding="utf-8").strip()
    assert expected.startswith(f"{enforcer}.{rule}: "), f"{folder}/expected.txt names another rule"
    root = tmp_path / "root"
    command = enforcer_command(enforcer, "--root", str(root))
    if (folder / "base").is_dir() and (folder / "head").is_dir():
        command += ["--base", make_two_commits(folder, root)]
    elif (folder / "git.txt").is_file():
        make_committed(folder, root)
    else:
        root.mkdir()
        copy_tree(folder, root)
    if (folder / "step.txt").is_file():
        command += ["--step", (folder / "step.txt").read_text(encoding="utf-8").strip()]
    if (folder / "message.txt").is_file():
        command += ["--message-file", str(folder / "message.txt")]
    done = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", check=False)
    assert done.returncode == 1, f"exit {done.returncode}, not 1\n{done.stdout}{done.stderr}"
    assert done.stdout.splitlines() == expected.splitlines(), done.stdout + done.stderr


def test_the_enforcers_hold_the_rules_of_7_3() -> None:
    """A rule dropped from an enforcer, with its folder, would leave no trace in the runner."""
    held = {(enforcer, rule) for enforcer, rules in RULES_OF_7_3.items() for rule in rules}
    assert set(list_planted()) == held
    # Original 42, plus 3 directives, 3 feature rules, names.operations and 4 layer rules.
    # The retrospective merge restriction was retired on 2026-12-15.
    assert len(held) == 52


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
