"""Defect: the `imports` contracts of `[tool.importlinter]` pass a tree that breaks them, or break a
tree that keeps them, or a file off the waiting list imports a waiting provider's package unseen
(02, 7.1 and 7.3: `imports` is carried by import-linter, with its contracts in `pyproject.toml`;
R-02-13). Each case checks a small Git tree with import-linter's own use case (`create_report`,
the one behind `lint-imports`), through `tools/quality/_contracts.check_tree`, and the provider
half also through the `imports` enforcer, so that its line is the rule's.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
QUALITY = ROOT / "tools" / "quality"
sys.path.append(str(QUALITY))  # after the standard library (_launch.py)

import _contracts  # noqa: E402 (the enforcers' folder is not a package)


def make_tree(folder: Path, files: dict[str, str]) -> Path:
    """A Git tree with the repository's `imports.toml` and the files given, every file added."""
    tree = folder / "tree"
    files = {"tools/quality/imports.toml": (QUALITY / "imports.toml").read_text("utf-8"), **files}
    for path, text in files.items():
        (tree / path).parent.mkdir(parents=True, exist_ok=True)
        (tree / path).write_text(text, encoding="utf-8", newline="\n")
    for package in {p.parent for p in tree.glob("src/mission_control/**/*.py")}:
        for folder_ in (package, *package.parents):
            if folder_ == tree / "src":
                break
            (folder_ / "__init__.py").touch()
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    for args in (["init", "--quiet"], ["add", "--all"]):
        subprocess.run(["git", "-C", str(tree), *args], env=env, check=True, capture_output=True)
    return tree


def test_a_tree_that_keeps_every_contract(tmp_path: Path) -> None:
    tree = make_tree(tmp_path, {
        "src/mission_control/domain/engine/rules.py": "VALUE = 1\n",
        "src/mission_control/application/engine/tick.py":
            "from mission_control.domain.engine import rules\n",
    })  # fmt: skip
    found = _contracts.check_tree(tree)
    assert set(found) == {"layer", "driver", "provider", "workflow", "cel", "contract"}
    assert all(imports == [] for imports in found.values()), found


def test_a_lower_layer_importing_a_higher_one_breaks_the_layers_contract(tmp_path: Path) -> None:
    tree = make_tree(tmp_path, {
        "src/mission_control/application/engine/tick.py": "VALUE = 1\n",
        "src/mission_control/domain/engine/rules.py":
            '"""A rule."""\n\nfrom mission_control.application.engine import tick\n',
    })  # fmt: skip
    broken = _contracts.check_tree(tree)["layer"]
    assert [(i["importer"], i["line"]) for i in broken] == [
        ("mission_control.domain.engine.rules", 3)
    ], broken
