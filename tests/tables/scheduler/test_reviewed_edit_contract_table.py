"""A reviewed edit: only the checkpoint policy calls a judge; the contract still checks (14 §5)."""

import asyncio
import json

import pytest

from mission_control.application.engine.compute_activity import read_compute_contracts
from mission_control.application.engine.output_edits import EditedOutput, edited_contract
from mission_control.application.engine.session_collaborators import EntrySubmitDesk
from mission_control.application.refusals import RefusalFactory
from mission_control.domain.engine.canonical_json import hash_bytes, hash_canonical
from mission_control.domain.engine.compiler.registry.release_registries import release_registries
from mission_control.domain.surface.edge_types import Refusal

REFUSALS = RefusalFactory(release_registries())

REPORT = {
    "name": "report",
    "form": "file",
    "media_type": "text/markdown",
    "required": True,
    "standard": False,
    "schema": None,
    "facts": [],
    "max_bytes": 131072,
    # RS-1's contract_profile:fixture-report@1: a judge and a person stand behind the producer's
    # revision, and its candidate is registered; neither is a rejudge policy for an edit.
    "requires": [{"judged_under": "rubric:report@1"}, {"reviewed_by_person": True}],
    "candidate_registration": {"target": "effect:rs1-candidate@1", "required_facets": ["topic"]},
}
FACT = {"name": "done", "pointer": "/done", "type": "boolean"}


def resolve(row):
    raw = json.dumps({"operator": "loop", "outputs": [row]}).encode()
    contract = hash_canonical(read_compute_contracts([row]).outputs[0])
    return edited_contract(raw, "report", contract, REFUSALS)


@pytest.mark.parametrize(
    ("row", "state"),
    [
        (REPORT, None),  # editable: requires and registration call for no judge
        (REPORT | {"facts": [FACT]}, "REJUDGE_REQUIRED"),  # a declared fact would go stale
        (REPORT | {"form": "structured"}, "REJUDGE_REQUIRED"),
    ],
)
def test_who_calls_for_a_judge(row, state):
    contract = resolve(row)
    if state is None:
        assert not isinstance(contract, Refusal) and contract.name == "report"
    else:
        assert isinstance(contract, Refusal) and (contract.code, contract.reason) == (
            state,
            "contract",
        )


def test_an_unreadable_seal_and_a_moved_contract_are_refused():
    unreadable = edited_contract(b"{}", "report", "x", REFUSALS)
    assert isinstance(unreadable, Refusal)
    assert (unreadable.code, unreadable.reason) == ("ACT_INVALID", "configuration")
    raw = json.dumps({"outputs": [REPORT]}).encode()
    moved = edited_contract(raw, "report", "sha256:" + "0" * 64, REFUSALS)
    assert isinstance(moved, Refusal) and moved.code == "REJUDGE_REQUIRED"


@pytest.mark.parametrize(
    ("claims", "outcome"),
    [
        ({"facets": {"topic": "sdk"}, "assertions": ["E1", "E2", "E3"]}, "recorded"),
        ({}, "refused"),  # the registration's deterministic checks still run on the edit
    ],
)
def test_the_edit_is_checked_with_its_parents_claims(claims, outcome):
    contract = resolve(REPORT)
    data = b"# SDK report\nParent edit.\n"
    desk = EntrySubmitDesk(EditedOutput((contract,)), set())
    answer = asyncio.run(desk.submit("edit", "report", hash_bytes(data), len(data), claims, data))
    assert answer.outcome == outcome
