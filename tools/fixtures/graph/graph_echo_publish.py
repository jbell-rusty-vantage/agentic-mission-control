"""Publish and independently resolve an approved echo configuration through the local API."""

import argparse
import json
from pathlib import Path
from uuid import uuid4

from tools.dev.runs import Client
from tools.fixtures.graph.graph_session import ROOT, save
from tools.fixtures.graph.provision_catalog_fixture import require

from mission_control.adapters.local.missionctl_profile import read_profile_file


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--ref", default="workflow:echo@1")
    args = parser.parse_args()
    seal = json.loads((args.out / "echo" / args.run_id / "submit.json").read_bytes())
    profile = ROOT / "deployments/local/.generated/profile/.missionctl/belllabs-local.json"
    client = Client(read_profile_file(profile))
    try:
        fields = {
            "ref": args.ref,
            "run_id": args.run_id,
            "configuration_hash": seal["configuration_hash"],
        }
        records = []
        dest = args.out / "echo" / args.run_id / "publication"
        receipts = dest / (
            "repeat-" + uuid4().hex + ".json"
            if (dest / "requests.json").exists()
            else "requests.json"
        )
        for _ in range(2):
            request = uuid4().hex
            res = client.http.post(
                "/v1/acts/workflow_publish", headers={"MC-Request-Id": request}, json=fields
            )
            env = res.json()
            records.append({"request": request, "status": res.status_code, "response": env})
            save(receipts, records)
            require(res.is_success and env.get("reply"), str(env))
        require(
            records[0]["response"]["reply"]["hash"] == records[1]["response"]["reply"]["hash"],
            "Changed publication",
        )
        require(
            records[1]["response"]["reply"]["created"] is False, "Replay added a new publication"
        )
    finally:
        client.http.close()
    reader = Client(read_profile_file(profile))
    try:
        opened = reader.read("catalog_show", {"ref": args.ref, "budget": 8000})
        save(dest / "reopened.json", opened)
        require(
            opened["admitted"] and opened["hash"] == records[0]["response"]["reply"]["hash"],
            "Workflow pin differs",
        )
        print(args.ref, opened["hash"], flush=True)
    finally:
        reader.http.close()


if __name__ == "__main__":
    main()
