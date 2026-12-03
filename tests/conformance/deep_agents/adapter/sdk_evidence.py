"""Inputs and retained observations for the four Temporal SDK cases of 06 §18.4."""

from importlib.metadata import version
from pathlib import Path

import yaml
from tests.acceptance.test_03_manifest_and_compiler import FIXTURES
from tests.conformance.deep_agents.cell_evidence import (
    EVIDENCE,
    ROOT,
    SUITES,
    verify_report,
    write_document,
)

from mission_control.application.authoring.provider_source import read_provider_table

SDK_CASES = {
    "closed_scope": ("closed_scope", "signal the completed scope workflow"),
    "closing": ("closing_cancel", "cancel the workflow at end_session"),
    "interrupt": ("interrupt", "signal interrupt during the first model call"),
    "late_hint": ("interrupt", "signal interrupt at the terminal checkpoint"),
    "normal_return": ("interrupt", "signal interrupt after the drive returns its result"),
    "shutdown": ("worker_shutdown", "shutdown the worker during the first model call"),
}


def verify_sdk_reports(walk, reports, *, record):
    assert reports.keys() == SDK_CASES.keys()
    inputs = {
        "manifest": yaml.safe_load(walk.manifest),
        "inputs": walk.inputs,
        "model": yaml.safe_load((FIXTURES / "seed_f0/model/default@1.yaml").read_bytes()),
        "provider_table": read_provider_table(Path(walk.env["MC_PROVIDER_TABLE_DIR"])).version,
        "provider_pin": version("deepagents"),
        "temporalio": version("temporalio"),
    }
    for group in dict.fromkeys(group for group, _ in SDK_CASES.values()):
        cases = {}
        observed = {}
        receipt = {}
        for scenario, (name, action) in SDK_CASES.items():
            if name != group:
                continue
            cases[scenario] = {**inputs, "action": action}
            actual = reports[scenario]
            receipt[scenario] = actual
            persisted = {
                key: value
                for key, value in actual.items()
                if key not in {"run", "workflow", "resumed_at", "resume_delay_seconds"}
            }
            persisted["drives"] = [list(pair) for pair in actual["drives"]]
            persisted["workflow_activity_errors"] = [
                list(pair) for pair in actual["workflow_activity_errors"]
            ]
            if actual["resume_delay_seconds"] is not None:
                persisted["resumed_within_40_seconds"] = actual["resume_delay_seconds"] < 40
            observed[scenario] = persisted
        path = Path("adapter") / f"sdk_{group}.json"
        result = verify_report(
            SUITES / "adapter",
            "Temporal SDK " + group,
            cases,
            version("deepagents"),
            EVIDENCE / path,
            record=record,
            observations={"temporalio": version("temporalio"), "scenarios": observed},
        )
        write_document(
            ROOT / ".generated/conformance/deep_agents" / path, {**result, "runs": receipt}
        )
