"""Exercise the public publication boundary and a callee's sealed input contract."""

import argparse
import json
import os
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path
from uuid import UUID, uuid4, uuid5

import yaml
from tests.conformance.fixtures.graph_research_gateway import ResearchGateway
from tools.dev.runs import Client, Refused, pages
from tools.fixtures.graph.graph_covered_fixture import start_checked, wait_for
from tools.fixtures.graph.graph_session import ROOT, save
from tools.fixtures.graph.graph_session_two import check, documents
from tools.fixtures.graph.provision_catalog_fixture import OPS, Fixture, require

from mission_control.adapters.local.missionctl_profile import read_profile_file


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument(
        "--run-id", help="Reopen the original waiting refusal and stop it after verification"
    )
    args = parser.parse_args()
    base = args.out / "covered-call/contracts"
    dest = base / uuid4().hex
    profile = ROOT / "deployments/local/.generated/profile/.missionctl/belllabs-local.json"
    fixture = Fixture(profile, None, {}, "s2-contract-" + uuid4().hex[:8] + "-")
    schema = "schema:echo-topic@1"
    ref = "workflow:echo-strict@1"
    fixture.mint("publisher", "publisher", "publisher", [], ["schema:echo-topic"])
    families = [
        "schema:echo-topic",
        "schema:text",
        "workflow:echo-strict",
        "workflow:echo",
        "provider:deep_agents",
        "transfer_profile:standard",
        "model:research-synthesis",
    ]
    author_profile = fixture.mint("author", "agent", "author", OPS, families)
    author = Client(read_profile_file(Path(author_profile["profile_file"])))
    owner = Client(read_profile_file(profile))
    try:
        item = {"ref": schema, "body": {"document": {"type": "string", "const": "allowed"}}}
        try:
            fixture.call("publisher", "catalog_put", {"document": json.dumps(item)})
        except RuntimeError as error:
            if "ITEM_VERSION_EXISTS" not in str(error):
                raise
        pinned = owner.read("catalog_show", {"ref": schema, "budget": 8000})
        require(
            pinned["admitted"] and json.loads(pinned["body"]) == item["body"], "Schema mismatch"
        )
        save(dest / "schema.json", pinned)
        docs = documents(Path(os.environ["DEV_SPECS_DIR"]) / "issues/notes/graph-sessions")

        def manifest(key):
            body = docs[key].replace(b"provider:deep_agents@1", b"provider:deep_agents@0.7.43")
            return yaml.safe_load(body.replace(b"model:scripted@1", b"model:research-synthesis@1"))

        callee = manifest("echo")
        callee["workflow"]["key"] = "echo-strict"
        callee["workflow"]["inputs"][0]["schema"] = schema
        parent = manifest("covered-call")
        parent["workflow"]["stages"][1]["workflow"] = ref

        def body(doc):
            return yaml.safe_dump(doc, sort_keys=False).encode()

        with ThreadingHTTPServer(("127.0.0.1", 18921), ResearchGateway) as server:
            server.barrier = threading.Event()
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                sources = sorted(base.glob("*/publication.json"))
                if sources:
                    fields = json.loads(sources[0].read_bytes())["fields"]
                else:
                    source = start_checked(
                        body(callee), owner, author, dest / "template", {"topic": "allowed"}
                    )
                    seal = json.loads((dest / "template" / source / "submit.json").read_bytes())
                    fields = {
                        "ref": ref,
                        "run_id": source,
                        "configuration_hash": seal["configuration_hash"],
                    }
                published = owner.call("workflow_publish", fields)
                save(dest / "publication.json", {"fields": fields, "reply": published})
                denials = {}
                for name, client, request in (
                    ("scoped-author", author, fields),
                    (
                        "changed-configuration",
                        owner,
                        fields | {"configuration_hash": "sha256:" + "0" * 64},
                    ),
                ):
                    try:
                        client.call("workflow_publish", request)
                    except Refused as error:
                        require(error.codes, "Missing refusal code")
                        denials[name] = error.codes
                    else:
                        raise AssertionError(name + " unexpectedly published")
                save(dest / "publication-refusals.json", denials)
                wrong = manifest("covered-call")
                wrong["workflow"]["stages"][0]["outputs"][0] = {
                    "name": "topic",
                    "form": "file",
                    "media_type": "text/plain",
                }
                mismatch = check(author, body(wrong), dest, "wrong-form")
                require(
                    any(
                        v["code"] == "CALL_INTERFACE_INVALID" and v["reason"] == "type"
                        for v in mismatch.get("refusals", [])
                    ),
                    "Incompatible form passed",
                )

                def early_start(parent_id):
                    child_id = str(uuid5(UUID(parent_id), "covered/delegated/1"))
                    responses = {}
                    for action in ("launch_start", "run_show"):
                        try:
                            owner.call(action, {"run_id": child_id})
                        except Refused as error:
                            require(bool(error.codes), "Expected a public refusal")
                            responses[action] = error.codes
                        else:
                            raise AssertionError("Early child launch bypassed the parent")
                    pending = owner.call("run_show", {"run_id": parent_id})
                    require(pending["status"] == "pending", "Parent started before approval")
                    save(
                        dest / "early-start.json",
                        {
                            "parent": pending,
                            "child_id": child_id,
                            "operations": responses,
                        },
                    )

                run_id = args.run_id or start_checked(
                    body(parent), owner, author, dest, {}, before_approval=early_start
                )

                def finished():
                    units = list(pages(owner.read, run_id, "run_units", "units"))
                    return (
                        units
                        if any(
                            u["address"] == "delegated"
                            and u["settlement"] == "refused"
                            and u["status"] == "waiting"
                            for u in units
                        )
                        else None
                    )

                units = wait_for(
                    finished, "Incompatible covered input did not reach its refusal hold"
                )
                view = owner.call("run_show", {"run_id": run_id})
                save(dest / "parent.json", {"run": view, "units": units})
                delegated = next(u for u in units if u["address"] == "delegated")
                reader = next(u for u in units if u["address"] == "read")
                require(
                    delegated["status"] == "waiting"
                    and reader["first_model_call_at"] is None
                    and not view["accepted"],
                    "Callee accepted incompatible input",
                )
                child = str(uuid5(UUID(run_id), "covered/delegated/1"))
                try:
                    owner.call("run_show", {"run_id": child})
                except Refused as error:
                    require(error.codes == ("RUN_NOT_FOUND",), "Unexpected child disposition")
                    save(dest / "child.json", {"id": child, "disposition": error.codes})
                else:
                    raise AssertionError("Created a child for incompatible input")
                save(dest / "stop.json", owner.call("control_stop", {"run_id": run_id}))
                print(dest, flush=True)
            finally:
                server.shutdown()
    finally:
        author.http.close()
        owner.http.close()


if __name__ == "__main__":
    main()
