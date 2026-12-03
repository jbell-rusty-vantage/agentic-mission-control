"""Recover the worker at three distinct durable boundaries."""

from tests.acceptance.provider_resume_walks import crash_walk
from tests.conformance.deep_agents.cell_evidence import verify_cell
from tests.conformance.deep_agents.crash_cells import crash_inputs


def verify(*, record=False):
    proofs = {}
    cases = ("ac-2", "ac-3", "record-ac-3")
    for case in cases:
        crash_walk(case, conformance=True, proofs=proofs)
    verify_cell("resume_session", crash_inputs(cases), proofs["ac-2"], record=record)
