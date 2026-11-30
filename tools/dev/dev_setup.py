"""`./dev setup`: install every tool at its pin, then the Git hooks (specification 02, 7.4).

`uv sync --all-groups --locked` installs every tool at the version `uv.lock` pins (prek, ruff, mypy,
pytest among them), and refuses rather than rewrite a lock that is out of date. `prek install` then
writes the Git hooks of `.pre-commit-config.yaml`: `pre-commit`, which runs `./dev check`;
`commit-msg`, which checks the trailers; and `post-commit`, the first of the two passes after a
commit (docs/BUILD.md). Run once in a clone.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HOOK_TYPES = ("pre-commit", "commit-msg", "post-commit")
# `./dev check` needs these two; the post-commit hook cannot fail a commit (docs/BUILD.md).
REQUIRED_HOOKS = ("pre-commit", "commit-msg")


def hooks_dir() -> Path:
    """The hooks folder of this clone, or of its main tree when run in a Git worktree."""
    done = subprocess.run(
        ["git", "-C", str(ROOT), "rev-parse", "--git-path", "hooks"],
        capture_output=True,
        text=True,
        check=False,
    )
    relative = Path(done.stdout.strip() or ".git/hooks")
    return relative if relative.is_absolute() else ROOT / relative


def installed_hooks() -> dict[str, bool]:
    """Each hook type, and whether a prek shim for it is installed."""
    folder = hooks_dir()
    found = {}
    for name in HOOK_TYPES:
        hook = folder / name
        found[name] = hook.is_file() and "prek" in hook.read_text(
            encoding="utf-8", errors="replace"
        )
    return found


def missing_required_hooks() -> list[str]:
    """The hooks `./dev check` needs that this clone lacks; none when the variable CI is set."""
    if os.environ.get("CI"):
        return []
    installed = installed_hooks()
    return [name for name in REQUIRED_HOOKS if not installed[name]]


def setup() -> int:
    uv = shutil.which("uv")
    if uv is None:
        print(
            "dev: uv is not on PATH\n  fix: install uv (https://docs.astral.sh/uv/)",
            file=sys.stderr,
        )
        return 3
    steps = [
        [uv, "sync", "--all-groups", "--locked"],
        [uv, "run", "--no-sync", "prek", "install"]
        + [arg for name in HOOK_TYPES for arg in ("--hook-type", name)],
    ]
    for command in steps:
        print(f"$ uv {' '.join(command[1:])}", file=sys.stderr)
        if subprocess.run(command, cwd=ROOT, check=False).returncode != 0:
            return 1
    missing = [name for name, ok in installed_hooks().items() if not ok]
    if missing:
        print(f"dev: prek ran, and these hooks are still missing: {missing}", file=sys.stderr)
        return 1
    print(f"dev: set up; hooks installed: {', '.join(HOOK_TYPES)}", file=sys.stderr)
    return 0
