"""The tools `./dev` calls from outside the repository: where each is, and how it is run."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
UV_MISSING = "uv is not on PATH\n  fix: install uv (https://docs.astral.sh/uv/), then ./dev setup"


def find_uv() -> str | None:
    """The path of `uv`, or None. Without it `./dev setup` exits 3 (the environment is not ready),
    and `./dev check` and `./dev accept` exit 2 (could not run); each prints UV_MISSING."""
    return shutil.which("uv")


def run_in_environment(*args: str) -> int | None:
    """`uv run --no-sync python -X utf8 <args>` in the repository's environment, from its root, its
    output passed through: the one runner of `tools/dev/`'s scripts that need the environment.
    None when uv is not on PATH."""
    uv = find_uv()
    if uv is None:
        return None
    command = [uv, "run", "--no-sync", "--project", str(ROOT), "python", "-X", "utf8", *args]
    return subprocess.run(command, cwd=ROOT, check=False).returncode


def run_git(*args: str, cwd: Path = ROOT) -> str | None:
    """Git's output with the white space around it removed, or None when Git failed."""
    done = subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    return done.stdout.strip() if done.returncode == 0 else None
