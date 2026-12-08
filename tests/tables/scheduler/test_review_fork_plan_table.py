"""The fork planner's two sources: a point reruns its stage, a signed review does not (15 §9.2)."""

import pytest

from mission_control.application.engine.fork_plans import REVIEWED_SNAPSHOT, ForkVariant, prepare


def edge(source):
    return {"source": source}


GRAPH = {
    "order": ["write", "review", "notify"],
    "stages": {
        "write": {"incoming": []},
        "review": {"incoming": [edge("write")]},
        "notify": {"incoming": [edge("review")]},
    },
}
HEADS = [{"address": "write", "output": "report", "revision_id": "C", "position": 7, "facts": {}}]


def snapshot(definition, point, graph=GRAPH):
    return {
        "graph": graph,
        "definition": definition,
        "address": definition,
        "point": point,
        "prior_heads": HEADS,
        "price_pin": None,
    }


REVIEW = {"kind": REVIEWED_SNAPSHOT, "round": 1, "act": "A", "packet_hash": "P", "revisions": ["C"]}


@pytest.mark.parametrize(
    ("definition", "point", "graph", "frontier", "level"),
    [
        # A provider point inside the writer resumes the writer and reruns what depends on it.
        ("write", {"kind": "turn_end"}, GRAPH, ["write", "review", "notify"], "turn_end"),
        # A signed review keeps the writer's head and its own signature; only what follows it runs.
        ("review", REVIEW, GRAPH, ["notify"], REVIEWED_SNAPSHOT),
        # A review with nothing after it (RS-1): the line reruns nothing at all.
        (
            "review",
            REVIEW,
            {
                "order": ["write", "review"],
                "stages": {k: GRAPH["stages"][k] for k in ("write", "review")},
            },
            [],
            REVIEWED_SNAPSHOT,
        ),
    ],
)
def test_frontier_and_restore_level(definition, point, graph, frontier, level):
    plan = prepare(snapshot(definition, point, graph), (ForkVariant("child", {"USD": "0.10"}),))
    assert [row["address"] for row in plan["frontier"]] == frontier
    assert plan["restore_level"] == level
    assert plan["reuse"] == HEADS
    assert plan["workspace_snapshot"] is None


def test_a_review_source_carries_its_signature_into_the_plan():
    plan = prepare(snapshot("review", REVIEW), (ForkVariant("child", {"USD": "0.10"}),))
    assert plan["source"]["point"] == REVIEW
    assert [row["reason"] for row in plan["frontier"]] == ["after the signed review"]
