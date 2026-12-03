"""Defect: `./dev search` no longer ranks the entry that answers a known question among its first
results, after a change to the search (02, 7.4; R-02-64; FV-D172, FV-D175).

The cases are `tools/search/cases/questions.yaml`. 7.4: the check "runs inside `./dev check` only
when a file of the search itself changes against the base of 7.3". `./dev check` holds that by
leaving this file out of its run while no file of `tools/search/` differs from the base
(`dev_check.find_test_files`); nothing here is skipped, since A8's search 3 counts a skipped test
as a hit. A case marked `specifications: true` is one only where `DEV_SPECS_DIR` names the
specifications' folder: without it, it is not among the cases.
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


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["words"])
def test_search_case(case: dict[str, Any]) -> None:
    found = [doc.path for doc in load_search().find(ROOT, case["words"], case["within"])]
    assert case["answer"] in found, f"{case['words']!r}: {case['answer']} not in {found}"
