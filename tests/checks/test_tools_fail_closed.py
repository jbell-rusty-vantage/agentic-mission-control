"""Defect: `lint.ruff` or `types.check` passes when its tool exits 1 and says nothing the rule can
read, so a tool that broke reads as a clean tree (02, 7.3; round 1's testing-1-8 and testing-1-9).
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
QUALITY = ROOT / "tools" / "quality"
sys.path.append(str(QUALITY))  # after the standard library: `types` is also its module's name

from _enforcer import Context, EnforcerError  # noqa: E402 (the enforcers' folder is no package)
from _tree import Tree  # noqa: E402


def load(name: str) -> Any:
    spec = importlib.util.spec_from_file_location(f"{name}_enforcer", QUALITY / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[f"{name}_enforcer"] = module
    spec.loader.exec_module(module)
    return module


def silent_failure(*_args: object, **_kwargs: object) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess([], 1, stdout="something went wrong\n", stderr="")


def test_ruff_failing_with_no_line_is_exit_2(monkeypatch: pytest.MonkeyPatch) -> None:
    lint = load("lint")
    monkeypatch.setattr(lint, "run_tool", silent_failure)
    tree = Tree(Context(root=ROOT, base=None, step=None))
    with pytest.raises(EnforcerError, match="exited 1 with no line read"):
        lint.run_ruff(tree, ["check"], ["a.py"], lint.CHECK_LINE)


def test_mypy_failing_with_no_line_is_exit_2(monkeypatch: pytest.MonkeyPatch) -> None:
    types_enforcer = load("types")
    monkeypatch.setattr(types_enforcer, "run_tool", silent_failure)
    with pytest.raises(EnforcerError, match="exited 1 with no error line read"):
        list(types_enforcer.run_mypy(ROOT, ["a.py"], "", ROOT / "pyproject.toml"))
