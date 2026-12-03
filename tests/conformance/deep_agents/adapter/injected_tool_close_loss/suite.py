"""Prove recovery when the worker dies with the tool close still buffered."""

from pathlib import Path

from tests.acceptance.provider_resume_walks import INJECTED_TOOL_CLOSE, crash_input, crash_walk
from tests.conformance.deep_agents.cell_evidence import EVIDENCE, verify_recording, verify_report


def verify(*, record=False):
    observations = {}
    crash_walk(INJECTED_TOOL_CLOSE, conformance=True, proofs=observations)
    observed = observations[INJECTED_TOOL_CLOSE]
    suite = Path(__file__).resolve().parent
    verify_recording(suite, observed, record=record)
    verify_report(
        suite,
        "Injected tool-close loss",
        {INJECTED_TOOL_CLOSE: crash_input(INJECTED_TOOL_CLOSE, conformance=True)},
        observed["pin"],
        EVIDENCE / "adapter/injected_tool_close_loss.json",
        record=record,
    )
