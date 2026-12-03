"""Recover the record after a terminal provider checkpoint commits."""

from tests.acceptance.provider_resume_walks import crash_walk
from tests.conformance.deep_agents.cell_evidence import verify_cell
from tests.conformance.deep_agents.crash_cells import crash_inputs


def verify(*, record=False):
    proofs = {}
    case = "log-completeness"
    crash_walk(case, conformance=True, proofs=proofs)
    verify_cell("log_completeness", crash_inputs([case]), proofs[case], record=record)
