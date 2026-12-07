"""Coordinator handoff receipts and independently named single-stage research outputs."""

import json
from hashlib import sha256

import pytest
from tests.acceptance.sdk_gateway_walk import compare, submission_for_run


def test_captured_submit_reply_binds_run_without_a_local_manifest():
    reply = {
        "run_id": "run-a",
        "workflow_id": "workflow-a",
        "approval_id": "approval-a",
        "configuration_hash": "configuration-a",
        "plan_hash": "plan-a",
    }
    result = {"result": {"structuredContent": {"reply": reply, "refusals": []}}}
    assert submission_for_run("run-a", result) == reply
    with pytest.raises(ValueError, match="different run"):
        submission_for_run("run-b", result)
    with pytest.raises(ValueError, match="refused"):
        submission_for_run("run-a", {"reply": None, "refusals": [{"code": "refused"}]})


def test_compare_follows_each_accepted_output_pointer(tmp_path):
    for run, stage, name in [
        ("primary", "analysis", "memo"),
        ("alternate", "research", "comparison"),
    ]:
        out = tmp_path / run
        filename = f"{stage}/{name}.json"
        (out / stage).mkdir(parents=True)
        sdk = {"name": "library", "source_ids": [run], "summary": f"Claim from {run}"}
        data = json.dumps({"sdks": [sdk]}).encode()
        (out / filename).write_bytes(data)
        digest = "sha256:" + sha256(data).hexdigest()
        (out / "receipt.json").write_text(
            json.dumps(
                {
                    "run_id": run,
                    "run": {"accepted": True},
                    "outputs": [
                        {
                            "stage": stage,
                            "name": name,
                            "file": filename,
                            "opened_hash": digest,
                            "recorded_hash": digest,
                        }
                    ],
                }
            )
        )
        (out / "selected-source.json").write_text(json.dumps({"tool": f"mcp__{run}__read"}))
    result = compare(tmp_path, "primary", "alternate")
    assert result["changed"][0]["alternate"]["source_ids"] == ["alternate"]
