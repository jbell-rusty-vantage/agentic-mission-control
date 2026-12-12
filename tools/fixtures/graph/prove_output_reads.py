"""Reopen an actual report and test an independent submitter's object and revocation boundaries."""

import argparse
import base64
import json
from pathlib import Path
from uuid import uuid4

from tools.dev.runs import Client
from tools.fixtures.graph.provision_catalog_fixture import ROOT, Fixture

from mission_control.adapters.local.missionctl_profile import read_profile_file
from mission_control.domain.engine.canonical_json import hash_bytes


def proof(run, historical, dest):
    owner_file = ROOT / "deployments/local/.generated/profile/.missionctl/belllabs-local.json"
    f = Fixture(owner_file, None, {}, f"s1-r-{uuid4().hex[:6]}-")
    owner = Client(read_profile_file(owner_file))
    request = {
        "run_id": run,
        "address": "investigate",
        "attempt": 1,
        "output": "report",
        "revision": 1,
    }
    report = owner.read("run_output", request)["revision"]
    samples = [
        owner.read("run_output_body", request | {"offset": off, "limit": 17})
        for off in range(0, report["size"] + 17, 17)
    ]
    actual = b"".join(base64.b64decode(p["data_base64"], validate=True) for p in samples)
    assert hash_bytes(actual) == report["hash"] and samples[-1]["returned_bytes"] == 0
    old = owner.read("run_output", request | {"run_id": historical})
    assert old["state"] == "absent"
    old_entry = owner.read(
        "run_entry", {"run_id": historical, "address": "investigate/attempt:1/session:1/entry:43"}
    )
    assert hash_bytes(old_entry["text"].encode()) == old_entry["hash"]
    ops = ["workflow_compose", "launch_submit", "run_output", "run_output_body"]
    minted = f.mint(
        "reader",
        "agent",
        "reader",
        ops,
        ["model:scripted", "provider:deep_agents", "transfer_profile:standard"],
    )
    reader = Client(read_profile_file(f.profiles["reader"]))
    other = reader.read("run_output_body", request)
    assert other["state"] == "absent"
    # The installation's standard delegated operator acts for this run's approving person.
    # Give the throwaway credential no standing after the read. The independent scoped
    # catalog principal above established object-level denial even with the read operation.
    revoked_scoped = owner.call("access_revoke_principal", {"principal_id": minted["principal"]})
    observer = f.mint("observer", "agent", "delegate", [], [])
    permitted = Client(read_profile_file(f.profiles["observer"]))
    try:
        original = permitted.read("run_output_body", request)
        assert original["state"] == "available" and original["hash"] == report["hash"]
    finally:
        revoked = owner.call("access_revoke_principal", {"principal_id": observer["principal"]})
    denied = permitted.http.post("/v1/reads/run_output_body", json=request)
    wire = denied.json()
    assert denied.status_code >= 400 and not wire.get("reply"), wire
    report_doc = {
        "run_id": run,
        "report": report,
        "slices": samples,
        "historical_run": historical,
        "historical_revision": old,
        "historical_body": old_entry,
        "other_principal": other,
        "grant_test_run": run,
        "scoped_revocation": revoked_scoped,
        "before_revocation": original,
        "revoked_principal": observer["principal"],
        "revocation": revoked,
        "after_revocation": {"status": denied.status_code, "response": wire},
    }
    dest.write_text(json.dumps(report_doc, indent=2) + "\n", encoding="utf-8")
    print(
        f"{run} revision {report['revision_id']}: {len(actual)} bytes verified. "
        f"Pre-upgrade report reopened. Revocation returned HTTP {denied.status_code}."
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run")
    parser.add_argument("historical")
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    proof(args.run, args.historical, args.out)
