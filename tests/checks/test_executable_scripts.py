"""Defect: a script with a shebang is held by Git without its executable bit, which Linux CI's lint
refuses (Ruff EXE001) while Windows, which keeps no such bit, never sees it (MCB-16's first push).

Every tracked file whose first bytes are `#!` has Git's mode 100755, so the check fails on Windows
before the push does.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_every_script_with_a_shebang_is_executable_in_git() -> None:
    listed = subprocess.run(
        ["git", "-C", str(ROOT), "ls-files", "--stage"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()
    missing = []
    for line in listed:
        meta, _, path = line.partition("\t")
        mode = meta.split()[0]
        file = ROOT / path
        if mode == "100644" and file.is_file():
            with file.open("rb") as handle:
                if handle.read(2) == b"#!":
                    missing.append(path)
    assert missing == [], f"run: git update-index --chmod=+x {' '.join(missing)}"
