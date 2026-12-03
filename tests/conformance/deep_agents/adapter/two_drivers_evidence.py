"""Run the standalone driver-fencing case and retain its result (06 §18.4)."""

from importlib.metadata import version

from temporalio import activity
from tests.conformance.deep_agents.cell_evidence import (
    EVIDENCE,
    ROOT,
    SUITES,
    case_source,
    verify_report,
    write_document,
)
from tests.conformance.deep_agents.two_drivers import verify_two_drivers


async def run_two_drivers(fixture, session, *, record=False):
    execution = activity.info()
    assert execution.activity_type == "drive_session"
    inputs = await verify_two_drivers(fixture, session)
    name = "Two drivers"
    result = verify_report(
        SUITES / "adapter",
        name,
        {
            name: {
                "source": case_source("two_drivers.py"),
                "activity": execution.activity_type,
                **inputs,
            }
        },
        version("deepagents"),
        EVIDENCE / "adapter/two_drivers.json",
        record=record,
    )
    write_document(ROOT / ".generated/conformance/deep_agents/adapter/two_drivers.json", result)
