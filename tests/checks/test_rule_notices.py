"""Defect: a rule listed in `tools/quality/notices.toml` still fails the check, a tree without the
file stops failing, or a misspelt entry loosens a rule without a word.

A notice is a violation printed on stderr after `notice: ` that leaves the exit 0 (docs/CHECKS.md).
The test runs the real Names enforcer on a copy of its planted `test` violation, with no notices
file, with one that lists `names.test`, and with one that misspells it.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PLANTED = ROOT / "tests" / "enforcers" / "names" / "test"
sys.path.append(str(ROOT / "tools" / "quality"))  # after the standard library: _launch.py

from _enforcer import NOTICES, enforcer_command  # noqa: E402 (the enforcers' folder: no package)

LINE = "names.test: tests/unit/test_tick.py: a test file outside the five folders of tests/"


def run_names(root: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        enforcer_command("names", "--root", str(root)),
        capture_output=True, text=True, encoding="utf-8", check=False,
    )  # fmt: skip


def write_notices(root: Path, rule: str) -> None:
    text = f'[[notice]]\nrule = "{rule}"\nwhy = "the test"\nsince = "2026-12-10"\n'
    (root / NOTICES).write_text(text, encoding="utf-8")


def test_a_listed_rule_reports_and_a_misspelt_one_stops_the_check(tmp_path: Path) -> None:
    shutil.copytree(PLANTED, tmp_path, dirs_exist_ok=True, ignore=shutil.ignore_patterns("*.txt"))

    plain = run_names(tmp_path)
    assert (plain.returncode, plain.stdout.splitlines()) == (1, [LINE]), plain.stderr

    write_notices(tmp_path, "names.test")
    noticed = run_names(tmp_path)
    assert (noticed.returncode, noticed.stdout) == (0, ""), noticed.stderr
    assert f"notice: {LINE}" in noticed.stderr.splitlines()

    write_notices(tmp_path, "names.tset")
    misspelt = run_names(tmp_path)
    assert (misspelt.returncode, misspelt.stdout) == (2, ""), misspelt.stderr
    assert "names.tset is not a rule of names" in misspelt.stderr
