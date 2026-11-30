"""The tools `./dev` calls from outside the repository: where each is, and what to do without it."""

from __future__ import annotations

import shutil

UV_MISSING = "uv is not on PATH\n  fix: install uv (https://docs.astral.sh/uv/), then ./dev setup"


def find_uv() -> str | None:
    """The path of `uv`, or None. A caller without it prints UV_MISSING and exits 3."""
    return shutil.which("uv")
