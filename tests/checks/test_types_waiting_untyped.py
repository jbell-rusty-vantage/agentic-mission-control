"""Defect: `types.check` fails a file off the waiting list for calling an unannotated function of a
waiting module, which 7.1 says is untyped for its callers (02, 7.1 and 7.3 `types.check`; 02's
build question 54).

mypy follows and types every module it imports, and strict mode's `disallow_untyped_calls` then
reports the caller. A tree whose waiting module has an unannotated function, and whose module off
the list calls it and uses what it gives, passes; the same tree with no waiting entry fails, with
the strict error in the caller.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.append(str(ROOT / "tools" / "quality"))  # after the standard library (_launch.py)

from _enforcer import enforcer_command  # noqa: E402 (the enforcers' folder is not a package)

WAITING_LIST = "tools/quality/waiting.toml"
CALLER = "src/mission_control/caller.py"
FILES = {
    "pyproject.toml": '[tool.mypy]\nmypy_path = "src"\nexplicit_package_bases = true\n',
    "src/mission_control/__init__.py": "",
    "src/mission_control/legacy/__init__.py": "",
    "src/mission_control/legacy/counts.py": (
        '"""A waiting module: its function is not annotated."""\n'
        "\n"
        "\n"
        "def make_count(text):\n"
        "    return len(text)\n"
    ),
    CALLER: (
        '"""Off the list: it calls the waiting function and uses what it gives."""\n'
        "\n"
        "from mission_control.legacy.counts import make_count\n"
        "\n"
        "\n"
        "def double_count(text: str) -> int:\n"
        "    count: int = make_count(text)\n"
        "    return count * 2\n"
    ),
}


def run_types(tmp_path: Path, waiting: str) -> subprocess.CompletedProcess[str]:
    """`types` on the tree of FILES, committed to the index, with `waiting` as its waiting list."""
    tree = tmp_path / "tree"
    for path, text in {**FILES, WAITING_LIST: waiting}.items():
        (tree / path).parent.mkdir(parents=True, exist_ok=True)
        (tree / path).write_text(text, encoding="utf-8", newline="\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    for args in (["init", "--quiet"], ["add", "--all"]):
        subprocess.run(["git", "-C", str(tree), *args], env=env, check=True, capture_output=True)
    return subprocess.run(
        enforcer_command("types", "--root", str(tree)),
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
    )  # fmt: skip


@pytest.mark.parametrize(
    "entry", ["src/mission_control/legacy/counts.py", "src/mission_control/legacy"]
)
def test_a_call_into_a_waiting_module_is_no_error_in_the_caller(tmp_path: Path, entry: str) -> None:
    waiting = f'[[waiting]]\npath = "{entry}"\nstep = 2\nowner = "none"\n'
    done = run_types(tmp_path, waiting)
    assert done.returncode == 0, done.stdout + done.stderr
    assert done.stdout == "", done.stdout


def test_the_same_call_off_the_list_fails_in_the_caller(tmp_path: Path) -> None:
    done = run_types(tmp_path, "# No entry: every file is off the list.\n")
    assert done.returncode == 1, done.stdout + done.stderr
    head = f'types.check: {CALLER}:7: Call to untyped function "make_count" in typed context'
    lines = [line for line in done.stdout.splitlines() if line.startswith(head)]
    assert len(lines) == 1, done.stdout
    assert lines[0].endswith("[no-untyped-call]"), done.stdout
