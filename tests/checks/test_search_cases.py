"""Defect: `./dev search` no longer ranks the entry that answers a known question among its first
results, after a change to the search (02, 7.4; R-02-64; FV-D172, FV-D175).

The cases are `tools/search/cases/questions.yaml`. `./dev check` includes them when a navigation
source changes against its base. Cases marked `specifications: true` run
when `DEV_SPECS_DIR` names the specifications folder.
"""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
SEARCH = ROOT / "tools" / "search"
ALL_CASES = yaml.safe_load((SEARCH / "cases" / "questions.yaml").read_text(encoding="utf-8"))
CASES = [
    case
    for case in ALL_CASES["cases"]
    if not case.get("specifications") or os.environ.get("DEV_SPECS_DIR")
]


def load_search() -> Any:
    spec = importlib.util.spec_from_file_location("search", SEARCH / "search.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["search"] = module  # its dataclasses look their module up while it loads
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def corpus() -> tuple[Any, Any, Any]:
    search = load_search()
    docs, stats = search.load_entries(ROOT)
    return search, docs, stats


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["words"])
def test_search_case(case: dict[str, Any], corpus: tuple[Any, Any, Any]) -> None:
    search, docs, stats = corpus
    ranked = search.rank_bm25(docs, search.tokenize(case["words"]), stats=stats)
    found = {doc.path: doc for _, doc in ranked[: case["within"]]}
    assert case["answer"] in found, f"{case['words']!r}: {case['answer']} not in {list(found)}"
    passage = found[case["answer"]]
    for fact in case.get("contains", []):
        assert fact in "\n".join(passage.lines), f"{fact!r} missing from {passage.title}"
