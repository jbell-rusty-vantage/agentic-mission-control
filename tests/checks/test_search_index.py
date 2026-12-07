"""Defect: `./dev search` answers from an index that no longer matches its sources, or ranks
otherwise from its index than in memory (02, 7.4: `./dev docs` "rebuilds its index"; R-02-64).

The search reads `.generated/search-index.json` only while it is fresh (the same source bytes and
`DEV_SPECS_DIR`, the same code), and else ranks in memory. Each test builds a small tree of its
own: `docs/`, guides, one family file of canon/ and, where named, a specifications' folder.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
SEARCH = ROOT / "tools" / "search" / "search.py"
DOCS_GENERATED = ROOT / "tools" / "dev" / "docs_generated.py"
QUERIES = (
    "blob states",
    "urgent stop fence",
    "code map of the modules",
    "handoff page",
    "lost",
    "zebra",
)

CODE_MAP = """\
# Code map

The code map of the modules and their homes.

## Domain

The domain holds the urgent stop fence and its blob states.

## Adapters

```
## not a heading inside a fence
```
The adapters write the rows.
"""
HANDOFF = """\
---
title: Handoff page
tags: [handoff, session]
questions:
  - what did the last session leave
---
# Handoff

The handoff page of the session.

### Open

A stop is urgent when the fence is raised.
"""
GUIDE = "# Guide\n\nRead the code map first; then the handoff page.\n"
FOLDER_GUIDE = "# Folder guide\n\nThe adapters' guide: wrappers and rows.\n"
CLOSED_SETS = """\
entries:
- name: blob states
  members: [present, deleted, lost]
  words: |
    The states a blob is in.
    A lost blob is not present.
  decided_by: [FV-D110]
- name: fence kinds
  meaning: The kinds of a fence.
  words: An urgent stop raises the fence.
"""
SPECIFICATION = "# 02 Code organization\n\n## 7.4 Commands\n\nThe search rebuilds its index.\n"


def load_search() -> Any:
    spec = importlib.util.spec_from_file_location("search", SEARCH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["search"] = module  # its dataclasses look their module up while it loads
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def search(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.delenv("DEV_SPECS_DIR", raising=False)
    return load_search()


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def make_tree(folder: Path, canon: bool = True) -> Path:
    tree = folder / "tree"
    write(tree / "docs" / "CODE-MAP.md", CODE_MAP)
    write(tree / "docs" / "HANDOFF.md", HANDOFF)
    write(tree / "AGENTS.md", GUIDE)
    write(tree / "src" / "adapters" / "AGENTS.md", FOLDER_GUIDE)
    write(tree / ".scratch" / "walk" / "clone" / "AGENTS.md", GUIDE)
    write(tree / "tests" / "fixtures" / "AGENTS.md", "# A fixture's guide, not read\n")
    if canon:
        write(tree / "canon" / "closed-sets.yaml", CLOSED_SETS)
    return tree


def make_specifications(folder: Path) -> Path:
    specs = folder / "specs"
    write(specs / "mc" / "02-code-organization.md", SPECIFICATION)
    return specs


def assert_same_both_ways(search: Any, tree: Path) -> None:
    """Every query ranks the same entries with the same scores from the index as in memory."""
    assert search.read_index(tree) is not None, "the index is not fresh"
    for words in QUERIES:
        indexed = search.rank(tree, words, use_index=True)
        in_memory = search.rank(tree, words, use_index=False)
        assert indexed == in_memory, words


def run_main(search: Any, capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str]:
    code = search.main(list(argv))
    return code, capsys.readouterr().out


# ------------------------------------------------------------------ the same results both ways


def test_the_index_ranks_as_memory_does(search: Any, tmp_path: Path) -> None:
    tree = make_tree(tmp_path)
    search.write_index(tree)
    assert (tree / ".generated" / "search-index.json").is_file()
    docs, stats = search.read_index(tree)
    in_memory = search.load_corpus(tree) + search.read_canon_rows(tree)
    assert docs == in_memory
    assert stats == search.measure([search.weigh(d) for d in in_memory])
    assert {d.path for d in docs} >= {
        "docs/CODE-MAP.md",
        "docs/HANDOFF.md",
        "AGENTS.md",
        "src/adapters/AGENTS.md",
        "canon/closed-sets.yaml#blob states",
    }
    assert {"tests/fixtures/AGENTS.md", ".scratch/walk/clone/AGENTS.md"}.isdisjoint(
        d.path for d in docs
    )
    assert_same_both_ways(search, tree)


def test_the_printed_results_are_the_same_both_ways(
    search: Any, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tree = make_tree(tmp_path)
    runs = (
        ("blob states", "--root", str(tree)),
        ("urgent stop", "--root", str(tree), "--json"),
        ("urgent stop", "--root", str(tree), "--type", "Handoff"),
        ("session", "--root", str(tree), "--tag", "handoff"),
        ("--list-types", "--root", str(tree)),
    )
    search.write_index(tree)
    assert search.read_index(tree) is not None
    indexed = [run_main(search, capsys, *argv) for argv in runs]
    (tree / ".generated" / "search-index.json").unlink()
    in_memory = [run_main(search, capsys, *argv) for argv in runs]
    assert indexed == in_memory
    assert indexed[0][0] == 0 and "Decided by: FV-D110" in indexed[0][1]


def test_the_specifications_are_indexed_with_their_folder(
    search: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tree = make_tree(tmp_path)
    monkeypatch.setenv("DEV_SPECS_DIR", str(make_specifications(tmp_path)))
    search.write_index(tree)
    found = [d.path for d in search.find(tree, "rebuilds its index", 3)]
    assert "specs/mc/02-code-organization.md" in found
    assert_same_both_ways(search, tree)

    # Another DEV_SPECS_DIR, or none, is not the index's: the search ranks in memory.
    monkeypatch.delenv("DEV_SPECS_DIR")
    assert search.read_index(tree) is None
    assert "specs/mc/02-code-organization.md" not in [
        d.path for d in search.find(tree, "rebuilds its index", 8)
    ]
    other = make_specifications(tmp_path / "other")
    monkeypatch.setenv("DEV_SPECS_DIR", str(other))
    assert search.read_index(tree) is None


# ------------------------------------------------------------------ a source changed afterwards


def test_a_changed_document_is_not_missed(search: Any, tmp_path: Path) -> None:
    tree = make_tree(tmp_path)
    search.write_index(tree)
    assert search.find(tree, "zebra", 3) == []
    write(tree / "docs" / "HANDOFF.md", HANDOFF + "\nA zebra crossed the fence.\n")
    assert search.read_index(tree) is None
    assert [d.path for d in search.find(tree, "zebra", 3)] == ["docs/HANDOFF.md"]


def test_a_change_of_the_same_size_and_time_is_not_missed(search: Any, tmp_path: Path) -> None:
    """The index holds each source's hash, not its size and time: a word swapped for another of
    its length, the file's time set back, is still seen."""
    tree = make_tree(tmp_path)
    page = tree / "docs" / "CODE-MAP.md"
    search.write_index(tree)
    before = page.stat()
    page.write_text(CODE_MAP.replace("adapters", "aardvark"), encoding="utf-8", newline="\n")
    os.utime(page, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert page.stat().st_size == before.st_size
    assert search.read_index(tree) is None
    assert "docs/CODE-MAP.md" in [d.path for d in search.find(tree, "aardvark", 3)]


def test_a_new_or_deleted_source_is_not_missed(search: Any, tmp_path: Path) -> None:
    tree = make_tree(tmp_path)
    search.write_index(tree)
    write(tree / "docs" / "new" / "zebra.md", "# Zebra\n\nA zebra page.\n")
    assert search.read_index(tree) is None
    assert [d.path for d in search.find(tree, "zebra", 3)] == ["docs/new/zebra.md"]

    search.write_index(tree)
    (tree / "docs" / "new" / "zebra.md").unlink()
    assert search.read_index(tree) is None
    assert search.find(tree, "zebra", 3) == []


def test_renaming_an_acceptance_node_invalidates_its_selector(search: Any, tmp_path: Path) -> None:
    tree = make_tree(tmp_path)
    source = tree / "tests/acceptance/test_walk.py"
    walk = 'def test_first():\n    """Replay the suspended worker."""\n'
    write(source, walk)
    search.write_index(tree)
    query = "suspended worker"
    assert search.find(tree, query, 1)[0].path == "tests/acceptance/test_walk.py::test_first"

    write(source, walk.replace("test_first", "test_resumed"))
    assert search.read_index(tree) is None
    assert search.find(tree, query, 1)[0].path == "tests/acceptance/test_walk.py::test_resumed"


def test_a_changed_canon_row_is_not_missed(search: Any, tmp_path: Path) -> None:
    tree = make_tree(tmp_path)
    search.write_index(tree)
    write(tree / "canon" / "closed-sets.yaml", CLOSED_SETS.replace("lost]", "zebra]"))
    assert search.read_index(tree) is None
    assert [d.path for d in search.find(tree, "zebra", 3)] == ["canon/closed-sets.yaml#blob states"]


def test_an_index_of_other_code_is_not_fresh(search: Any, tmp_path: Path) -> None:
    tree = make_tree(tmp_path)
    target = search.write_index(tree)
    index = json.loads(target.read_text(encoding="utf-8"))
    index["builders"] = ["0" * 64 for _ in index["builders"]]
    target.write_text(json.dumps(index), encoding="utf-8")
    assert search.read_index(tree) is None


def test_a_fresh_index_is_what_the_search_reads(search: Any, tmp_path: Path) -> None:
    """While its sources are unchanged the search answers from the index, not from the files: an
    entry's title changed in the index alone is what it prints."""
    tree = make_tree(tmp_path)
    target = search.write_index(tree)
    index = json.loads(target.read_text(encoding="utf-8"))
    for entry in index["entries"]:
        entry["title"] = "from the index"
    target.write_text(json.dumps(index), encoding="utf-8")
    assert {d.title for d in search.find(tree, "blob states", 3)} == {"from the index"}
    assert "from the index" not in {
        d.title for d in search.find(tree, "blob states", 3, use_index=False)
    }


# ------------------------------------------------------------------ no index


def test_a_missing_or_broken_index_falls_back(search: Any, tmp_path: Path) -> None:
    tree = make_tree(tmp_path)
    assert not (tree / ".generated").exists()
    assert search.read_index(tree) is None
    found = [d.path for d in search.find(tree, "blob states", 3)]
    assert found[0] == "canon/closed-sets.yaml#blob states"

    for broken in ("", "{not json", "[]", '{"format": 1}'):
        write(tree / ".generated" / "search-index.json", broken)
        assert search.read_index(tree) is None, broken
        assert [d.path for d in search.find(tree, "blob states", 3)] == found


# ------------------------------------------------------------------ `./dev docs` writes it


def test_dev_docs_writes_the_index(search: Any, tmp_path: Path) -> None:
    """`./dev docs`'s generated files (`tools/dev/docs_generated.py`) write the index in a tree
    with no `src/`, as 00's fixture tree is; `--check` writes none."""
    tree = make_tree(tmp_path, canon=False)
    env = {k: v for k, v in os.environ.items() if k != "DEV_SPECS_DIR"}
    command = [sys.executable, "-X", "utf8", str(DOCS_GENERATED), "--root", str(tree)]
    checked = subprocess.run(
        [*command, "--check"], env=env, capture_output=True, text=True, check=False
    )
    assert checked.returncode == 0, checked.stdout + checked.stderr
    assert not (tree / ".generated").exists()
    done = subprocess.run(command, env=env, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "dev: wrote .generated/search-index.json" in done.stderr
    assert_same_both_ways(search, tree)
