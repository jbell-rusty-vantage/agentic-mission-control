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
from _enforcer import enforcer_command  # noqa: E402

CODEX = "src/mission_control/adapters/codex"
WAITING = f'[[waiting]]\npath = "{CODEX}"\nstep = 2\nowner = "06"\n'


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


def test_a_file_off_the_list_importing_a_waiting_provider_breaks_the_provider_contract(
    tmp_path: Path,
) -> None:
    files = {
        "tools/quality/waiting.toml": WAITING,
        f"{CODEX}/lane.py": "VALUE = 1\n",
        "src/mission_control/bootstrap/work_process.py":
            '"""The work process."""\n\nfrom mission_control.adapters.codex import lane\n',
    }  # fmt: skip
    tree = make_tree(tmp_path, files)
    broken = _contracts.check_tree(tree)["provider"]
    assert [(i["importer"], i["half"]) for i in broken] == [
        ("mission_control.bootstrap.work_process", "waiting")
    ], broken
    done = subprocess.run(
        enforcer_command("imports", "--root", str(tree)),
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
    )  # fmt: skip
    assert done.returncode == 1, done.stdout + done.stderr
    assert done.stdout.splitlines() == [
        "imports.provider: src/mission_control/bootstrap/work_process.py:3: a waiting provider's "
        "package, adapters/codex/, is imported by a file off the waiting list"
    ], done.stdout


def test_the_same_import_from_a_waiting_file_keeps_it(tmp_path: Path) -> None:
    """7.1: every enforcer skips the files of the waiting list as importers."""
    files = {
        "tools/quality/waiting.toml": WAITING + '\n[[waiting]]\npath = "src/mission_control/old"\n'
        'step = 2\nowner = "none"\n',
        f"{CODEX}/lane.py": "VALUE = 1\n",
        "src/mission_control/old/runner.py": "from mission_control.adapters.codex import lane\n",
    }  # fmt: skip
    tree = make_tree(tmp_path, files)
    assert _contracts.check_tree(tree)["provider"] == []
