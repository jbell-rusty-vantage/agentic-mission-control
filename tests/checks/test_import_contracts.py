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
    assert set(found) == {
        "layer",
        "driver",
        "provider",
        "workflow",
        "cel",
        "contract",
        "surface",
        "handler",
        "handler_independence",
        "engine_door",
    }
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


def test_a_domain_that_keeps_the_layer_rules_of_an_operation(tmp_path: Path) -> None:
    """A spec importing domain types, a handler importing its service, a service importing its
    port, and the engine importing the service: no rule of an operation is broken."""
    tree = make_tree(tmp_path, {
        "src/mission_control/domain/catalog/catalog_types.py": "VALUE = 1\n",
        "src/mission_control/application/ports/catalog_port.py": "VALUE = 1\n",
        "src/mission_control/application/catalog/items.py":
            "from mission_control.application.ports import catalog_port\n",
        "src/mission_control/application/catalog/catalog_surface.py":
            "from mission_control.domain.catalog import catalog_types\n",
        "src/mission_control/application/catalog/catalog_handlers.py":
            "from mission_control.application.catalog import catalog_surface, items\n",
        "src/mission_control/application/engine/tick.py":
            "from mission_control.application.catalog import items\n",
    })  # fmt: skip
    found = _contracts.check_tree(tree)
    for rule in ("surface", "handler", "handler_independence", "engine_door"):
        assert found[rule] == [], (rule, found[rule])


def test_a_surface_module_outside_application_is_no_spec(tmp_path: Path) -> None:
    """`adapters/providers/deep_agents/graph_surface.py` is named like a spec but is not one: it
    may import an adapter."""
    tree = make_tree(tmp_path, {
        "src/mission_control/adapters/providers/deep_agents/kernel.py": "VALUE = 1\n",
        "src/mission_control/adapters/providers/deep_agents/graph_surface.py":
            "from mission_control.adapters.providers.deep_agents import kernel\n",
    })  # fmt: skip
    assert _contracts.check_tree(tree)["surface"] == []


def test_a_handler_that_reaches_a_port_through_its_service_is_kept(tmp_path: Path) -> None:
    """The handler rule reads direct imports only, and the engine door indirect ones too."""
    tree = make_tree(tmp_path, {
        "src/mission_control/application/ports/catalog_port.py": "VALUE = 1\n",
        "src/mission_control/application/catalog/items.py":
            "from mission_control.application.ports import catalog_port\n",
        "src/mission_control/application/catalog/catalog_handlers.py":
            "from mission_control.application.catalog import items\n",
        "src/mission_control/application/catalog/catalog_reads.py":
            "from mission_control.application.catalog import catalog_handlers\n",
        "src/mission_control/application/engine/tick.py":
            '"""Tick."""\n\nfrom mission_control.application.catalog import catalog_reads\n',
    })  # fmt: skip
    found = _contracts.check_tree(tree)
    assert found["handler"] == [], found["handler"]
    assert [(i["importer"], i["imported"], i["line"]) for i in found["engine_door"]] == [
        (
            "mission_control.application.engine.tick",
            "mission_control.application.catalog.catalog_reads",
            3,
        )
    ], found["engine_door"]
