"""Defect: `shells.generated` passes a committed file that `./dev docs` writes from the registry or
the canon, though it differs from what its sources give (02, 7.3 `shells.generated`; 7.4
`./dev docs`; 01's AC-14 reads the committed `skills/mission-control/entries.json`).
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.append(str(ROOT / "tools" / "quality"))  # after the standard library (_launch.py)

from _enforcer import enforcer_command  # noqa: E402 (the enforcers' folder is not a package)

ENTRIES = "skills/mission-control/entries.json"


def test_a_hand_edited_entries_file_fails(tmp_path: Path) -> None:
    tree = tmp_path / "tree"
    files = {ENTRIES: '{"entries": []}\n', "src/mission_control/__init__.py": ""}
    for path, text in files.items():
        (tree / path).parent.mkdir(parents=True, exist_ok=True)
        (tree / path).write_text(text, encoding="utf-8", newline="\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    for args in (["init", "--quiet"], ["add", "--all"]):
        subprocess.run(["git", "-C", str(tree), *args], env=env, check=True, capture_output=True)
    done = subprocess.run(
        enforcer_command("shells", "--root", str(tree)),
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
    )  # fmt: skip
    assert done.returncode == 1, done.stdout + done.stderr
    line = f"shells.generated: {ENTRIES}: not what ./dev docs writes from its sources"
    assert done.stdout.splitlines() == [line], done.stdout
