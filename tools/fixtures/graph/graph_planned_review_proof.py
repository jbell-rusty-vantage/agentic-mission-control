"""Check the protected planner host and reopen the unreviewed neighbor through the public API."""

import argparse
import json
import os
from pathlib import Path
from uuid import uuid4

import yaml
from tools.dev.runs import Client
from tools.fixtures.graph.graph_review_proof import raw
from tools.fixtures.graph.graph_session import ROOT, save
from tools.fixtures.graph.graph_session_two import check, documents
from tools.fixtures.graph.provision_catalog_fixture import require

from mission_control.adapters.local.missionctl_profile import read_profile_file

NEIGHBOR = "0a131d51-19dc-5375-886f-028e801b2a9c"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--profiles", type=Path, required=True)
    args = parser.parse_args()
    packet = Path(os.environ["DEV_SPECS_DIR"]) / "issues/notes/graph-sessions"
    source = documents(packet)["subgraph-inline-planned"]
    source = (
        source.replace(b"provider:deep_agents@1", b"provider:deep_agents@0.7.43")
        .replace(b"model:scripted@1", b"model:session2-map@1")
        .replace(b"schema:planned@1", b"schema:planned@1.1")
    )
    auth = json.loads(args.profiles.read_bytes())["author"]["profile_file"]
    author = Client(read_profile_file(Path(auth)))
    owner_path = ROOT / "deployments/local/.generated/profile/.missionctl/belllabs-local.json"
    owner = Client(read_profile_file(owner_path))
    try:
        control = check(author, source, args.out, "unguarded-control")
        require(control.get("outcome") == "passed", "Neighbor failed check")
        manifest = yaml.safe_load(source)
        host = next(s for s in manifest["workflow"]["stages"] if s["key"] == "installed")
        # Only the registered policy container is probed. No planner selector is yet registered.
        host["environment"] = {
            "approval_policy": [{"selector": {"tool": "install_fragment"}, "action": "ask"}]
        }
        proposed = yaml.safe_dump(manifest, sort_keys=False).encode()
        target = "/workflow/stages/installed/environment/approval_policy"
        checked = check(author, proposed, args.out, "review-required")
        require(
            any(r["where"] == target for r in checked.get("refusals", [])),
            "A protected host did not reject its unsupported policy",
        )
        fields = {"workflow_id": control["workflow_id"], "lock_hash": control["lock"]["hash"]}
        response = author.http.post(
            "/v1/acts/launch_submit",
            headers={"MC-Request-Id": uuid4().hex},
            files={
                "manifest": ("manifest.yaml", proposed),
                "request": (None, json.dumps(fields | {"inputs": {}}), "application/json"),
            },
        )
        submitted = response.json()
        save(args.out / "review-required-submit.json", submitted)
        require(
            submitted.get("reply") is None and submitted["refusals"], "Protected host submitted"
        )
        candidate = owner.call(
            "run_output",
            {
                "run_id": NEIGHBOR,
                "address": "planner",
                "attempt": 1,
                "output": "fragment",
                "revision": 1,
            },
        )
        task = raw(
            owner,
            "reads",
            "run_round",
            {"run_id": NEIGHBOR, "address": "installed", "round": 1},
        )
        require(task["envelope"].get("reply") is None, "Ordinary host exposed a checkpoint task")
        acts = {
            name: raw(owner, "acts", name, {})
            for name in ("access_request", "control_review_resolve")
        }
        require(all(reply["status"] == 404 for reply in acts.values()), "Person surface changed")
        save(
            args.out / "neighbor-review-boundary.json",
            {
                "run_id": NEIGHBOR,
                "fragment": candidate["revision"],
                "task_read": task,
                "act_probes": acts,
                "protected_run_created": False,
                "protected_inner_attempts": 0,
                "predicate": "Host policy refused before approval or run creation.",
            },
        )
    finally:
        owner.http.close()
        author.http.close()


if __name__ == "__main__":
    main()
