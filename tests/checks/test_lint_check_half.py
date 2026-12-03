"""Defect: `lint.ruff` passes a formatted file that `ruff check` refuses,
so a lint rule of `pyproject.toml` holds nothing (02, 7.3; FV-D135 EM-37).

The planted violation of `tests/enforcers/lint/ruff/` holds the format half alone: 18.4 gives each
rule one plant and one line. This check is the other half: a tree whose one file is formatted and
imports a name it never uses (ruff's F401), with the plant's `pyproject.toml`.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.append(str(ROOT / "tools" / "quality"))  # after the standard library (_launch.py)

from _enforcer import enforcer_command  # noqa: E402 (the enforcers' folder is not a package)

PLANTED = "src/mission_control/domain/planted.py"
UNUSED = '"""A planted file: formatted, with an import it never uses."""\n\nimport os\n'


def git(tree: Path, *args: str) -> None:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env |= {"GIT_AUTHOR_NAME": "check", "GIT_AUTHOR_EMAIL": "check@example.invalid"}
    env |= {"GIT_COMMITTER_NAME": "check", "GIT_COMMITTER_EMAIL": "check@example.invalid"}
    subprocess.run(["git", "-C", str(tree), *args], env=env, check=True, capture_output=True)


def test_a_formatted_file_with_an_unused_import_fails_lint(tmp_path: Path) -> None:
    tree = tmp_path / "tree"
    (tree / PLANTED).parent.mkdir(parents=True)
    shutil.copyfile(ROOT / "tests/enforcers/lint/ruff/pyproject.toml", tree / "pyproject.toml")
    (tree / PLANTED).write_text(UNUSED, encoding="utf-8", newline="\n")
    git(tree, "init", "--quiet")
    git(tree, "add", "--all")
    done = subprocess.run(
        enforcer_command("lint", "--root", str(tree)),
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
    )  # fmt: skip
    assert done.returncode == 1, done.stdout + done.stderr
    lines = done.stdout.splitlines()
    assert len(lines) == 1, done.stdout
    assert lines[0].startswith(f"lint.ruff: {PLANTED}:3: F401 "), done.stdout
