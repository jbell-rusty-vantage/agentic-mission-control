"""`./dev setup`: install every tool at its pin, then the Git hooks (specification 02, 7.4).

`uv sync --all-groups --locked` installs every tool at the version `uv.lock` pins (prek, ruff, mypy,
pytest among them), and refuses rather than rewrite a lock that is out of date. `prek install` then
writes the Git hooks of `.pre-commit-config.yaml`: `pre-commit`, which runs `./dev check`;
`commit-msg`, which checks the trailers; and `post-commit`, the first of the two passes after a
commit (docs/BUILD.md). Run once in a clone.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from toolchain import UV_MISSING, find_uv, run_git

ROOT = Path(__file__).resolve().parents[2]
HOOK_TYPES = ("pre-commit", "commit-msg", "post-commit")
# `./dev check` needs these two; the post-commit hook cannot fail a commit (docs/BUILD.md).
REQUIRED_HOOKS = ("pre-commit", "commit-msg")


def find_hooks_dir() -> Path:
    """The hooks folder of this clone, or of its main tree when run in a Git worktree."""
    relative = Path(run_git("rev-parse", "--git-path", "hooks") or ".git/hooks")
    return relative if relative.is_absolute() else ROOT / relative


def read_installed_hooks() -> dict[str, bool]:
    """Each hook type, and whether a prek shim for it is installed."""
    folder = find_hooks_dir()
    found = {}
    for name in HOOK_TYPES:
        hook = folder / name
        text = hook.read_text(encoding="utf-8", errors="replace") if hook.is_file() else ""
        found[name] = "prek" in text
    return found


def find_missing_hooks() -> list[str]:
    """The hooks `./dev check` needs that this clone lacks; none when the variable CI is set."""
    if os.environ.get("CI"):
        return []
    installed = read_installed_hooks()
    return [name for name in REQUIRED_HOOKS if not installed[name]]


def set_up() -> int:
    uv = find_uv()
    if uv is None:
        print(f"dev: {UV_MISSING}", file=sys.stderr)
        return 3
    # Last, the registry's snapshot `.generated/registry.json`, which no clone tracks and which
    # `canon.name` and `surfaces` read: without it `./dev check` cannot pass in a fresh clone
    # (7.4: `./dev setup`, then `./dev check`; 18.3 AC-1 step 3).
    snapshot = ROOT / "tools" / "dev" / "registry_snapshot.py"
    steps = [
        [uv, "sync", "--all-groups", "--locked"],
        [uv, "run", "--no-sync", "prek", "install"]
        + [arg for name in HOOK_TYPES for arg in ("--hook-type", name)],
        [uv, "run", "--no-sync", "python", "-X", "utf8", str(snapshot),
         str(ROOT / ".generated" / "registry.json")],
    ]  # fmt: skip
    for command in steps:
        print(f"$ uv {' '.join(command[1:])}", file=sys.stderr)
        if subprocess.run(command, cwd=ROOT, check=False).returncode != 0:
            return 1
    missing = [name for name, ok in read_installed_hooks().items() if not ok]
    if missing:
        print(f"dev: prek ran, and these hooks are still missing: {missing}", file=sys.stderr)
        return 1
    print(f"dev: set up; hooks installed: {', '.join(HOOK_TYPES)}", file=sys.stderr)
    return 0
