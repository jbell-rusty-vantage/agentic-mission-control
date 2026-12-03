"""Defect: ruff's S608 is silenced in a place that `tools/quality/sql-allowed.toml` does not list,
or left on in one it lists, so the allowed places have a second home that the completeness review
never reads (02, 5.6 and 7.3: the allowed places "are data", and a new row is a change it reads).
"""

from __future__ import annotations

import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_the_s608_ignores_are_the_allowed_places() -> None:
    rows = tomllib.loads((ROOT / "tools/quality/sql-allowed.toml").read_text(encoding="utf-8"))
    allowed = {row["path"] + "**" if row["path"].endswith("/") else row["path"]
               for row in rows["allowed"]}  # fmt: skip
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    ignores = project["tool"]["ruff"]["lint"]["per-file-ignores"]
    silenced = {pattern for pattern, rules in ignores.items() if "S608" in rules}
    assert silenced == allowed
