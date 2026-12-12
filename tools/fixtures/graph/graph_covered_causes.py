"""Exercise covered cause precedence and renew the parent history while a child is outstanding."""

import argparse
import asyncio
import copy
import json
import os
import threading
from datetime import UTC, datetime
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
from uuid import UUID, uuid4, uuid5

import yaml
from temporalio.client import Client as Temporal
from tests.conformance.fixtures.graph_research_gateway import ResearchGateway
from tests.conformance.fixtures.sdk_chat_gateway import content_text
from tools.dev.runs import Client, pages
from tools.fixtures.graph.graph_covered_fixture import start_checked, wait_for
from tools.fixtures.graph.graph_operator_fixture import OWNER
from tools.fixtures.graph.graph_research_fixture import items
from tools.fixtures.graph.graph_session import ROOT, save
from tools.fixtures.graph.graph_session_two import documents
from tools.fixtures.graph.provision_catalog_fixture import OPS, Fixture, require

from mission_control.adapters.local.missionctl_profile import read_profile_file
from mission_control_db_contract.disposable import read_env_file

PORT = 18926
MODEL = "model:covered-causes@1"
ARMS = ("rejected", "failed", "mixed", "fail-fast")


class CauseGateway(ResearchGateway):
    def decide(self, request):
        text = "\n".join(content_text(m["content"]) for m in request["messages"])
        if "COVERED_CAUSE_" in text:
            if self.server.hold:
                self.server.reached.set()
                if not self.server.release.wait(timeout=100):
                    raise ValueError("Timed out waiting for the parent history observation")
            if "COVERED_CAUSE_FAULT" in text:
                raise ValueError("Scripted invalid model request for covered failure")
            return None
        return super().decide(request)


async def renew(run):
    local = read_env_file(ROOT / "deployments/local/.generated/local.env")
    client = await Temporal.connect(
        local["MC_TEMPORAL_ADDRESS"], namespace=local["MC_TEMPORAL_NAMESPACE"]
    )
    query = f"McRun = '{run}' AND McKind = 'run'"
    rows = [row async for row in client.list_workflows(query)]
    require(len(rows) == 1, "Expected one current parent workflow")
    handle = client.get_workflow_handle(rows[0].id)
    first = (await handle.describe()).run_id
    await handle.signal("renew_history")
    async with asyncio.timeout(75):
        while True:
            after = (await handle.describe()).run_id
            if after != first:
                return {"workflow": rows[0].id, "first_history": first, "renewed_history": after}
            await asyncio.sleep(0.35)


def manifests(documents, name, ref):
    def install(key):
        body = yaml.safe_load(documents[key])
        body["workflow"]["environment"].update(provider="provider:deep_agents@0.7.43", model=MODEL)
        return body

    callee = install("echo")
    child = callee["workflow"]
    child["fail_fast"] = name == "fail-fast"
    stage = child["stages"][0]
    stage.update(
        instruction="COVERED_CAUSE_REJECT" if name == "rejected" else "COVERED_CAUSE_FAULT",
        on_reject="fail",
        on_fail="fail",
    )
    if name == "mixed":
        reject = copy.deepcopy(stage)
        reject.update(key="dissent", instruction="COVERED_CAUSE_REJECT")
        child["stages"].append(reject)
    caller = install("covered-call")
    call = caller["workflow"]["stages"][1]
    call["workflow"] = ref
    call["on_reject" if name == "rejected" else "on_fail"] = "fail"
    return [yaml.safe_dump(doc, sort_keys=False).encode() for doc in (callee, caller)]


def observe(owner, run):
    row = owner.call("run_show", {"run_id": run})
    return row if row["status"] == "ended" else None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--case", choices=ARMS, action="append")
    args = parser.parse_args()
    dest = args.out / datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    f = Fixture(OWNER, None, {}, "s2-cause-" + uuid4().hex[:8] + "-")
    pub = f.mint("publisher", "publisher", "model", [], ["model:covered-causes"])
    auth = f.mint(
        "author",
        "agent",
        "author",
        OPS,
        [
            "workflow:echo",
            "model:covered-causes",
            "schema:text",
            "provider:deep_agents",
            "transfer_profile:standard",
        ],
    )
    save(dest / "profiles.json", {"publisher": pub, "author": auth})
    model = {
        **items()["model:research-synthesis@1"],
        "model": "covered-causes",
        "base_url": f"http://127.0.0.1:{PORT}/v1",
    }
    pin = f.call(
        "publisher", "catalog_put", {"document": json.dumps({"ref": MODEL, "body": model})}
    )
    save(dest / "model.json", pin)
    author = Client(read_profile_file(Path(auth["profile_file"])))
    owner = Client(read_profile_file(OWNER))
    fresh = Client(read_profile_file(OWNER))
    docs = documents(Path(os.environ["DEV_SPECS_DIR"]) / "issues/notes/graph-sessions")
    stamp = int(datetime.now(UTC).timestamp())
    rows = []
    try:
        with ThreadingHTTPServer(("127.0.0.1", PORT), CauseGateway) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                for index, name in enumerate(args.case or ARMS, 1):
                    area = dest / name
                    ref = f"workflow:echo@{index + 2}.{stamp}"
                    echo, caller = manifests(docs, name, ref)
                    server.hold = False
                    source = start_checked(
                        echo, owner, author, area / "publication", {"topic": "sdk"}
                    )
                    source_end = wait_for(partial(observe, owner, source), "source did not end")
                    save(area / "publication" / "ended.json", source_end)
                    seal = json.loads((area / "publication" / source / "submit.json").read_bytes())
                    save(
                        area / "publication.json",
                        owner.call(
                            "workflow_publish",
                            {
                                "run_id": source,
                                "configuration_hash": seal["configuration_hash"],
                                "ref": ref,
                            },
                        ),
                    )
                    server.hold = name == "rejected"
                    server.reached = threading.Event()
                    server.release = threading.Event()
                    try:
                        parent = start_checked(caller, owner, author, area, {})
                        child = str(uuid5(UUID(parent), "covered/delegated/1"))
                        if server.hold:
                            require(server.reached.wait(80), "Child model did not reach barrier")
                            child_open = fresh.call("run_show", {"run_id": child})
                            require(child_open["status"] == "active", "Child was not outstanding")
                            renewal = asyncio.run(renew(parent))
                            save(
                                area / parent / "history-renewal.json",
                                {"outstanding_child": child_open, **renewal},
                            )
                    finally:
                        server.release.set()
                    ce = wait_for(partial(observe, fresh, child), "covered child did not end")
                    pe = wait_for(
                        partial(observe, fresh, parent), "caller did not apply the selected handler"
                    )
                    cu = list(pages(fresh.read, child, "run_units", "units"))
                    pu = list(pages(fresh.read, parent, "run_units", "units"))
                    call = next(u for u in pu if u["address"] == "delegated")
                    expected = "rejected" if name == "rejected" else "failed"
                    receipt = {
                        "parent": pe,
                        "child": ce,
                        "caller_units": pu,
                        "child_units": cu,
                        "pin": ref,
                        "policy": "on_reject" if expected == "rejected" else "on_fail",
                    }
                    save(area / parent / "independent-reader.json", receipt)
                    require(
                        ce["result"] == ("failed" if name == "fail-fast" else "completed")
                        and not ce["accepted"],
                        str(ce),
                    )
                    require(
                        not pe["accepted"] and call["status"] == expected and not call["held"],
                        str(call),
                    )
                    require(call["first_model_call_at"] is None and call["attempt"] == 1, str(call))
                    require(
                        all(
                            u["status"] == "cancelled" and u["attempt"] == 0
                            for u in pu
                            if u["address"] == "read"
                        ),
                        str(pu),
                    )
                    if name == "mixed":
                        require(
                            {u["status"] for u in cu} == {"rejected", "failed"},
                            "Secondary rejection lost",
                        )
                    rows.append(
                        {"case": name, "parent": parent, "child": child, "caller_status": expected}
                    )
                    save(dest / "register.json", rows)
                    print(rows[-1], flush=True)
            finally:
                server.shutdown()
    finally:
        for client in (author, owner, fresh):
            client.http.close()


if __name__ == "__main__":
    main()
