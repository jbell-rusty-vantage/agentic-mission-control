"""Defect: the sweep's search 2 fails on a double that `stand-ins.toml` lists with its step not
reached, or lets an unlisted one pass; or it reads the working tree beside the head (02, A8: "A
hit of search 2 that `stand-ins.toml` lists, with `ends_at_step` not yet reached, is printed and
does not fail"; A10: lines 2 to 4 check H).
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "dev"))

import dev_sweep  # noqa: E402 (tools/dev is not a package)
from _enforcer import Context  # noqa: E402 (dev_sweep has put tools/quality on the path)
from _tree import Tree  # noqa: E402

LISTED = "src/mission_control/domain/clock.py"
UNLISTED = "src/mission_control/domain/store.py"
STAND_INS = """[[standin]]
name = "FakeClock"
path = "src/mission_control/domain/clock.py"
stands_in_for = "the clock of 05"
specification = "05, 15.2"
ends_at_step = 2
"""


def git(tree: Path, *args: str) -> None:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env |= {"GIT_AUTHOR_NAME": "check", "GIT_AUTHOR_EMAIL": "check@example.invalid"}
    env |= {"GIT_COMMITTER_NAME": "check", "GIT_COMMITTER_EMAIL": "check@example.invalid"}
    subprocess.run(["git", "-C", str(tree), *args], env=env, check=True, capture_output=True)


def write(tree: Path, path: str, text: str) -> None:
    (tree / path).parent.mkdir(parents=True, exist_ok=True)
    (tree / path).write_text(text, encoding="utf-8", newline="\n")


def test_a_listed_double_is_printed_and_an_unlisted_one_is_a_hit(tmp_path: Path) -> None:
    tree = tmp_path / "tree"
    write(tree, "README.md", "base\n")
    git(tree, "init", "--quiet")
    git(tree, "add", "--all")
    git(tree, "commit", "--quiet", "--message", "base")
    write(tree, "tools/quality/stand-ins.toml", STAND_INS)
    write(tree, LISTED, "class FakeClock:\n    now = 0\n")
    write(tree, UNLISTED, "class InMemoryStore:\n    rows = 0\n")
    git(tree, "add", "--all")
    git(tree, "commit", "--quiet", "--message", "head")
    write(tree, "src/mission_control/domain/beside.py", "class StubBeside:\n    x = 0\n")

    reading = Tree(Context(root=tree, base=None, step=None))
    paths = dev_sweep.changed_files(reading, "HEAD~1")
    assert "src/mission_control/domain/beside.py" not in paths  # the head, not the working tree
    found = list(dev_sweep.search_doubles(reading, paths, 1))
    lines, code = dev_sweep.judge(found, [])
    assert code == 1, lines  # the unlisted double is a hit
    listed = [line for line in lines if line.startswith(f"sweep.2: {LISTED}:")]
    marked = "(listed in tools/quality/stand-ins.toml)"
    assert listed, lines
    assert all(line.endswith(marked) for line in listed), lines
    assert not any("has no ruling" in line for line in listed), lines  # no ruling owed (A8)
    assert any(line.startswith(f"sweep.2: {UNLISTED}:") for line in lines), lines

    # Its step reached (ends_at_step 2, a gate of step 2): the listed double fails too.
    late = list(dev_sweep.search_doubles(reading, paths, 2))
    assert any(f.path == LISTED and not f.candidate and not f.listed for f in late), late


def test_checkpoint_refusals_are_distinct_from_missing_work(tmp_path: Path) -> None:
    path = "src/mission_control/adapters/providers/deep_agents/checkpoint_store.py"
    write(
        tmp_path,
        path,
        """class ProviderSaver:
    def get_tuple(self):
        raise NotImplementedError("async only")
    async def adelete_thread(self):
        raise NotImplementedError("removal is by retention")
    async def aput(self):
        raise NotImplementedError("async only")
""",
    )
    tree = Tree(Context(root=tmp_path, base=None, step=None))
    assert [hit.text for hit in dev_sweep.search_unfinished(tree, [path])] == ["aput has no body"]
