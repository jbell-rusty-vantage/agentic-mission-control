from dataclasses import replace

import pytest
from tests.tables.scheduler.test_loop_controller import unit

from mission_control.domain.engine.compiler.compile_types import GraphExport
from mission_control.domain.engine.scheduler.completion import close_exports
from mission_control.domain.engine.scheduler.decisions import Complete, DecidedView
from mission_control.domain.engine.scheduler.state import AcceptedHeadView


@pytest.mark.parametrize("required", [True, False])
def test_identical_bytes_in_another_revision_lack_the_signature(required):
    old = AcceptedHeadView("write", "report", "same-digest", 4, "text/plain", "old", 1)
    guard = replace(
        unit("review", "review", "accepted"),
        kind="checkpoint",
        expansion={
            "signed_review": {
                "act": "signed",
                "packet_hash": "displayed",
                "round": 1,
                "revisions": ["old"],
            }
        },
    )
    export = GraphExport("product", "write", "report", "text", required, ("review",))
    view = DecidedView({"review": guard}, {}, {("write", "report"): old})
    outcome = Complete("completed", True, "closed")
    before = close_exports(outcome, [export], view)
    assert before.accepted and before.reviewed_exports["product"]["revision_id"] == "old"
    moved = replace(view, accepted_heads={("write", "report"): replace(old, revision_id="new")})
    after = close_exports(outcome, [export], moved)
    assert after.accepted is (not required)
    assert after.reviewed_exports is None
