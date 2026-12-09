"""The table of `domain/catalog/workflow_outline.py`: the stage-graph patterns search indexes for a
published workflow (21, owner 2026-12-09). Each case is one manifest of the workflow seed
(`deployments/workflow-seed/workflows/`) and the patterns an author must be able to find it by;
the runner asserts each listed pattern is produced and every produced word is in the vocabulary
`orient` publishes.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from mission_control.domain.catalog.workflow_outline import PATTERNS, outline
from mission_control.domain.engine.compiler.yaml_document import ParsedDocument, read_document

SEED = Path(__file__).resolve().parents[3] / "deployments" / "workflow-seed" / "workflows"
VOCABULARY = {word for group in PATTERNS.values() for word in group}
CASES = {
    "research-review.yml": {"signed review", "review packet", "export after review", "chain"},
    "research-two-vendors.yml": {"diamond", "join all", "placement file", "mixed models"},
    "triage-route.yml": {
        "route exclusive",
        "route else",
        "on_fail route",
        "binding collect",
        "optional binding",
        "output facts",
        "attempts",
    },
    "question-map.yml": {
        "map",
        "map item",
        "map max_concurrency",
        "map tolerate_failures",
        "reduce with operator",
        "operator dedupe",
    },
    "report-optimizer.yml": {
        "loop",
        "loop until",
        "loop carry",
        "loop on_exhausted",
        "stage model",
        "mixed models",
    },
    "findings-swarm.yml": {
        "parallel roots",
        "fan-in",
        "operator count_support",
        "binding collect",
        "signed review",
    },
    "delegate-call.yml": {"call", "call workflow", "chain"},
}


@pytest.mark.parametrize("name", sorted(CASES))
def test_workflow_outline_table(name: str) -> None:
    parsed = read_document((SEED / name).read_bytes())
    assert isinstance(parsed, ParsedDocument)
    shown = outline(parsed.value)
    produced = set(shown["patterns"])
    assert CASES[name] <= produced, sorted(CASES[name] - produced)
    unknown = {w for w in produced if w not in VOCABULARY and not w.startswith("operator ")}
    assert not unknown, sorted(unknown)
    addresses = [s["address"] for s in shown["stages"]]
    assert len(addresses) == len(set(addresses))
