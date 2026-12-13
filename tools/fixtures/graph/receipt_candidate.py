"""K1 follow-up. Requires a scoped KS worker with only the positive control assertion held."""

import argparse
import base64
import json
from copy import deepcopy
from pathlib import Path
from uuid import uuid4

import yaml
from tools.dev.runs import Client
from tools.fixtures.graph.graph_session import check, launch, save
from tools.fixtures.graph.provision_catalog_fixture import OPS, ROOT, Fixture, require
from tools.fixtures.graph.typed_candidate import FIXTURE

from mission_control.adapters.local.missionctl_profile import read_profile_file
from mission_control.domain.engine.canonical_json import hash_bytes


def reply(tool, **args):
    return {"tool_calls": [{"name": tool, "args": args}]}


def documents():
    model, workflow, profile = (
        yaml.safe_load((FIXTURE / f"{name}.yaml").read_bytes())
        for name in ("model", "workflow", "profile")
    )
    model["ref"] = "model:receipt-control@2"
    graph = workflow["workflow"]
    graph["environment"]["model"] = model["ref"]
    graph["key"] = "candidate-handoff"
    scripts = model["body"]["scripts"]
    target = profile["body"]["candidate_registration"]["target"]
    for stage in list(graph["stages"]):
        address = stage["key"]
        stage["outputs"].append({"name": "registration", "form": "receipt"})
        stage["instruction"] += " Then submit the confirmed registration receipt."
        for effect in ("effect:unrelated@1", target):
            scripts[address]["replies"].append(
                reply(
                    "submit_output",
                    output="registration",
                    value={"source": "report", "revision": 1, "target": effect},
                    stated={},
                )
            )
        reader = f"read_{address}"
        graph["stages"].append(
            {
                "key": reader,
                "kind": "agent",
                "instruction": "Open the bound report. Keep the candidate restricted for review.",
                "inputs": [
                    {"name": "draft", "from": f"{address}.report", "placement": "file"},
                    {"name": "proof", "from": f"{address}.registration", "placement": "file"},
                ],
                "outputs": [{"name": "note", "form": "text", "media_type": "text/plain"}],
            }
        )
        scripts[reader] = {
            "replies": [
                reply("read_file", file_path="/inputs/draft/report"),
                reply("read_file", file_path="/inputs/proof/registration"),
                reply("submit_output", output="note", value="Restricted for review.", stated={}),
            ],
            "when_exhausted": "stop",
        }
    return model, workflow, profile


def verify(owner, run):
    rows = {}
    for address in ("investigate", "missing_source"):
        values = {}
        for output in ("report", "registration"):
            request = {
                "run_id": run,
                "address": address,
                "attempt": 1,
                "revision": 1,
                "output": output,
            }
            row = owner.call("run_output", request)["revision"]
            opened = owner.call("run_output_body", request)
            data = base64.b64decode(opened["data_base64"], validate=True)
            require(
                row["hash"] == opened["hash"] == hash_bytes(data)
                and opened["revision_ref"] == row["revision_id"]
                and row["acceptance_position"],
                "Unverified revision",
            )
            values[output] = row
            if output == "registration":
                receipt = json.loads(data)
        report = values["report"]
        require(
            receipt["served_revision"] == report["revision_id"]
            and receipt["artifact"]["digest"] == report["hash"]
            and receipt["disposition"] == "applied"
            and receipt["registration_state"] == "restricted_candidate"
            and receipt["checks_passed"] is (address == "investigate")
            and "postconditions" not in receipt,
            "Receipt mismatch",
        )
        rows[address] = {
            "body": report["hash"],
            "registration": values["registration"]["revision_id"],
            "served_revision": receipt["served_revision"],
            "checks_passed": receipt["checks_passed"],
            "evidence": receipt["evidence_ref"],
        }
    return {"run": run, "controls": rows}


def require_registration(workflow):
    for reader in workflow["workflow"]["stages"][2:]:
        draft, proof = reader["inputs"]
        draft["needs"] = {"registered_by": "proof", "opened": True}
        proof["needs"] = {"form": "receipt", "opened": True}


def rejected_pairs(workflow):
    for name in ("missing", "optional", "selection", "other", "self", "alternate"):
        changed = deepcopy(workflow)
        draft, proof = changed["workflow"]["stages"][2]["inputs"]
        if name == "missing":
            draft["needs"]["registered_by"] = "none"
        elif name == "optional":
            proof["required"] = False
        elif name == "selection":
            draft["select"] = "/finding"
        elif name == "other":
            proof["from"] = "missing_source.registration"
        elif name == "self":
            draft["needs"]["registered_by"] = "draft"
        else:
            proof["from_any"] = [proof.pop("from"), "missing_source.registration"]
        yield name, yaml.safe_dump(changed, sort_keys=False).encode()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--guard-registration", action="store_true")
    parser.add_argument(
        "--owner",
        type=Path,
        default=ROOT / "deployments/local/.generated/profile/.missionctl/belllabs-local.json",
    )
    args = parser.parse_args()
    args.holds = None
    f = Fixture(args.owner, None, {}, f"proof-{uuid4().hex[:6]}-")
    model, workflow, profile = documents()
    families = [item["ref"].rsplit("@", 1)[0] for item in (profile, model)]
    f.mint("issuer", "publisher", "publisher", [], families)
    for item in (profile, model):
        try:
            f.call("issuer", "catalog_put", {"document": yaml.safe_dump(item, sort_keys=False)})
        except RuntimeError as error:
            if "ITEM_VERSION_EXISTS" not in str(error):
                raise
            existing = f.call("owner", "catalog_show", {"ref": item["ref"]})
            require(
                existing["admitted"] and yaml.safe_load(existing["body"]) == item["body"],
                "Pin changed",
            )
    author = f.mint(
        "author",
        "agent",
        "author",
        OPS,
        [
            *families,
            "transfer_profile:standard",
            "provider:deep_agents",
            "content_type:ai-engineer__evidence_report",
        ],
    )
    client = Client(read_profile_file(Path(author["profile_file"])))
    owner = Client(read_profile_file(args.owner))
    try:
        name = "proof-" + uuid4().hex[:8]
        if args.guard_registration:
            require_registration(workflow)
            for case, manifest in rejected_pairs(workflow):
                denied, _ = check(args, client, name + "-" + case, manifest)
                require(
                    denied.get("outcome") != "passed"
                    and "registered_by" in json.dumps(denied.get("refusals")),
                    "Unverified refusal " + case,
                )
        checked, body = check(
            args, client, name, yaml.safe_dump(workflow, sort_keys=False).encode()
        )
        launch(args, client, name, checked, body)
        run = next((args.out / name).glob("*/submit.json")).parent
        save(run / "verified.json", verify(owner, run.name))
        print(run / "verified.json")
    finally:
        client.http.close()
        owner.http.close()


if __name__ == "__main__":
    main()
