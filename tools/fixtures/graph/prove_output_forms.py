"""Run the code-change and typed receipt carriers through an installed worker."""

import argparse
import json
import re
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import yaml
from tests.conformance.deep_agents.return_code_change.suite import (
    AFTER,
    PATCH,
    proposal,
    repository,
    tree,
)
from tests.conformance.fixtures.sdk_chat_gateway import Gateway, content_text
from tools.dev.runs import Client
from tools.fixtures.graph.graph_session import check, launch, save
from tools.fixtures.graph.provision_catalog_fixture import OPS, ROOT, Fixture, require

from mission_control.adapters.local.missionctl_profile import read_profile_file


class FormsGateway(Gateway):
    @staticmethod
    def decide(request):
        messages = request["messages"]
        prompt = "\n".join(content_text(m["content"]) for m in messages if m["role"] == "user")
        calls = {c["id"]: c["function"]["name"] for m in messages for c in m.get("tool_calls", [])}
        replies = [
            (calls[m["tool_call_id"]], m["content"]) for m in messages if m["role"] == "tool"
        ]
        tools = dict(replies)
        names = {tool["function"]["name"] for tool in request["tools"]}
        if "open_reference" in names and "Reference change:" in prompt:
            if "open_reference" not in tools:
                handle = re.search(r"Reference change: (\S+)", prompt).group(1)
                return "open_reference", {"reference": handle}
            change = json.loads(json.loads(tools["open_reference"])["content"])
            require(change["result_tree"] == tree(AFTER), "Reviewer saw incorrect result tree")
            return "submit_output", {"output": "out", "value": change["result_tree"], "stated": {}}
        if "README" in prompt:
            if "write_file" not in tools:
                return "write_file", {"file_path": "/change.patch", "content": PATCH}
            return "submit_output", {"output": "change", "value": proposal(), "stated": {}}
        if "write_file" not in tools:
            return "write_file", {
                "file_path": "/report.md",
                "content": "The source describes model size.\n",
            }
        if "submit_output" not in tools:
            return "submit_output", {
                "output": "report",
                "value": "/report.md",
                "stated": {
                    "facets": {"subject_entity": "sdk"},
                    "assertions": ["asr-model-size-v1"],
                },
            }
        proposals = [
            json.loads(c["function"]["arguments"])
            for m in messages
            for c in m.get("tool_calls", [])
            if c["function"]["name"] == "submit_output"
        ]
        if not any(item.get("output") == "confirmation" for item in proposals):
            return "submit_output", {
                "output": "confirmation",
                "value": {"source": "report", "revision": 2, "target": "effect:rs1-candidate@1"},
                "stated": {},
            }
        if len(proposals) == 2:
            refused = json.loads(tools["submit_output"])
            require(
                "unverified_origin" in json.dumps(refused), "Uncommitted operation was not refused"
            )
        time.sleep(1)
        return "submit_output", {
            "output": "confirmation",
            "value": {"source": "report", "revision": 1, "target": "effect:rs1-candidate@1"},
            "stated": {},
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("form", choices=["code_change", "receipt"])
    parser.add_argument("ledger", type=Path)
    args = parser.parse_args()
    owner = ROOT / "deployments/local/.generated/profile/.missionctl/belllabs-local.json"
    opts = SimpleNamespace(out=args.ledger, owner=owner, holds=None, inputs={})
    fixture = Fixture(owner, None, {}, "s1-form-")
    ref = "model:form-proof@1"
    model = yaml.safe_load(
        (
            ROOT
            / "tests/acceptance/data/08_agent_configuration/sdk_gateway"
            / "items/model/release-gateway@1.yaml"
        ).read_bytes()
    )["body"]
    model.update(model="graph-forms", base_url="http://127.0.0.1:18915/v1")
    families = [
        "model:form-proof",
        "provider:deep_agents",
        "transfer_profile:standard",
        "contract_profile:typed-report",
        "content_type:ai-engineer__evidence_report",
    ]
    fixture.mint("publisher", "publisher", "issuer", [], ["model:form-proof"])
    fixture.mint("author", "agent", "author", OPS, families)
    client = Client(read_profile_file(fixture.profiles["author"]))
    if args.form == "code_change":
        name = "code-change/with-authorized-base"
        manifest = yaml.safe_load((args.ledger / "code-change/source.yaml").read_bytes())
        workflow = manifest["workflow"]
        workflow["inputs"] = [{"name": "repository", "form": "text", "max_bytes": 4096}]
        workflow["stages"][0]["inputs"] = [
            {"name": "repository", "from": "inputs.repository", "placement": "inline"}
        ]
        opts.inputs["repository"] = json.dumps(repository(), sort_keys=True)
    else:
        name = "receipt/committed-registration"
        manifest = yaml.safe_load(
            (ROOT / "tests/acceptance/data/typed_candidate/workflow.yaml").read_bytes()
        )
        workflow = manifest["workflow"]
        workflow["stages"] = workflow["stages"][:1]
        workflow["stages"][0]["outputs"].append({"name": "confirmation", "form": "receipt"})
    workflow["environment"]["model"] = ref
    server = ThreadingHTTPServer(("127.0.0.1", 18915), FormsGateway)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        seed = [
            fixture.call(
                "publisher",
                "catalog_put",
                {"document": yaml.safe_dump({"ref": ref, "body": model})},
            )
            for _ in range(2)
        ]
        require(seed[0]["hash"] == seed[1]["hash"], "Model pin changed on repeat")
        checked, body = check(
            opts, client, name, yaml.safe_dump(manifest, sort_keys=False).encode()
        )
        save(args.ledger / name / "seed.json", seed)
        launch(opts, client, name, checked, body)
    finally:
        server.shutdown()
        server.server_close()
        client.http.close()


if __name__ == "__main__":
    main()
