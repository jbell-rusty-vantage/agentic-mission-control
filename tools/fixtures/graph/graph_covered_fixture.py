"""Drive the covered echo and its cancellation through the installed launch and record surfaces."""

import argparse
import json
import os
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path
from uuid import UUID, uuid4, uuid5

import yaml
from tests.conformance.fixtures.graph_research_gateway import ResearchGateway
from tools.dev.runs import Client, NotReady, Refused, pages
from tools.fixtures.graph.graph_research_fixture import run
from tools.fixtures.graph.graph_session import ROOT, save
from tools.fixtures.graph.graph_session_two import check, documents
from tools.fixtures.graph.provision_catalog_fixture import OPS, Fixture, require
from tools.fixtures.graph.reopen_graph_handoff import reopen

from mission_control.adapters.local.missionctl_profile import read_profile_file


def start_checked(body, owner, author, base, inputs, *, before_approval=None):
    reply = check(author, body, base / "checks" / uuid4().hex, "installed")
    require(reply.get("outcome") == "passed", str(reply.get("refusals")))
    seal = author.call(
        "launch_submit",
        {"workflow_id": reply["workflow_id"], "lock_hash": reply["lock"]["hash"], "inputs": inputs},
        body,
    )
    run_id = seal["run_id"]
    folder = base / run_id
    save(folder / "submit.json", seal)
    plan = owner.call("launch_plan", {"run_id": run_id})
    shown = {k: plan[k] for k in ("configuration_hash", "plan_hash", "renderer_version")}
    pending = owner.call("launch_approval", {"approval_id": seal["approval_id"]})
    require(
        pending["state"] == "pending" and all(pending[k] == v for k, v in shown.items()),
        "Approval differs",
    )
    save(folder / "plan.json", plan)
    if before_approval is not None:
        before_approval(run_id)
    save(
        folder / "approve.json",
        owner.call("launch_approve", shown | {"approval_id": seal["approval_id"], "answer": "yes"}),
    )
    save(folder / "start.json", owner.call("launch_start", {"run_id": run_id}))
    return run_id


def wait_for(probe, message, timeout=150):
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        try:
            value = probe()
            if value:
                return value
        except NotReady:
            pass
        except Refused as error:
            if error.codes != ("RUN_NOT_FOUND",):
                raise
        time.sleep(0.4)
    raise TimeoutError(message)


def inspect(owner_path, out, run_id):
    fresh = Client(read_profile_file(owner_path))
    child = str(uuid5(UUID(run_id), "covered/delegated/1"))
    try:
        child_record = fresh.call("run_show", {"run_id": child})
        require(child_record["accepted"], "Child did not accept")
        rows = {}
        for label, r, stage, name in (
            ("seed", run_id, "seed", "topic"),
            ("echo", child, "echo", "answer"),
            ("delegated", run_id, "delegated", "answer"),
            ("reader", run_id, "read", "out"),
        ):
            revision, data = reopen(fresh, r, stage, name)
            require(data == "sdk", "Covered call changed the bound bytes at " + label)
            rows[label] = {"revision": revision, "text": data}
        parent = fresh.call("run_show", {"run_id": run_id})
        require(parent["accepted"], "Parent did not accept")
        entries = list(pages(fresh.read, run_id, "run_entries", "entries", limit=100, budget=32000))
        save(
            out / "covered-call" / run_id / "independent-reader.json",
            {
                "parent": parent,
                "child": child_record,
                "projections": rows,
                "call_entries": [e for e in entries if e["address"].startswith("delegated/")],
            },
        )
    finally:
        fresh.http.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action", choices=["seed", "check", "run", "reopen", "publish-wait", "cancel"]
    )
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--run-id")
    args = parser.parse_args()
    out = args.out
    base = out / "covered-call"
    owner_path = ROOT / "deployments/local/.generated/profile/.missionctl/belllabs-local.json"
    if args.action == "seed":
        f = Fixture(owner_path, None, {}, "s2-call-" + uuid4().hex[:7] + "-")
        save(
            base / "profiles.json",
            {
                "author": f.mint(
                    "author",
                    "agent",
                    "author",
                    OPS,
                    [
                        "workflow:echo",
                        "provider:deep_agents",
                        "transfer_profile:standard",
                        "model:research-synthesis",
                        "schema:text",
                    ],
                )
            },
        )
        return
    if args.action == "reopen":
        inspect(owner_path, out, args.run_id)
        return
    author_path = Path(json.loads((base / "profiles.json").read_bytes())["author"]["profile_file"])
    author = Client(read_profile_file(author_path))
    owner = Client(read_profile_file(owner_path))
    try:
        docs = documents(Path(os.environ["DEV_SPECS_DIR"]) / "issues/notes/graph-sessions")

        def installed(name):
            return (
                docs[name]
                .replace(b"provider:deep_agents@1", b"provider:deep_agents@0.7.43")
                .replace(b"model:scripted@1", b"model:research-synthesis@1")
            )

        body = installed("covered-call")
        if args.action in ("check", "run"):
            check(author, docs["covered-call"], base / "checks" / uuid4().hex, "source")
            reply = check(author, body, base / "checks" / uuid4().hex, "installed")
            require(reply.get("outcome") == "passed", str(reply.get("refusals")))
            cyclic = body.replace(b"key: covered-call", b"key: echo")
            refused = check(author, cyclic, base / "checks" / uuid4().hex, "cycle")
            require(
                any(r["code"] == "CALL_CYCLE" for r in refused.get("refusals", [])),
                "Cycle accepted",
            )
            if args.action == "run":
                run_id = run(out, owner_path, author, "covered-call", body, reply)
                inspect(owner_path, out, run_id)
        elif args.action == "publish-wait":
            echo = yaml.safe_load(installed("echo"))
            stages = echo["workflow"]["stages"]
            stages[0]["after"] = ["wait"]
            stages.insert(
                0,
                {
                    "key": "wait",
                    "kind": "wait",
                    "for": {"callback": "schema:text@1"},
                    "deadline": "none",
                },
            )
            template = yaml.safe_dump(echo, sort_keys=False).encode()
            publications = sorted((base / "echo-wait").glob("*/publish.json"))
            saved_source = publications[0].parent.name if publications else None
            source = (
                args.run_id
                or saved_source
                or start_checked(template, owner, author, base / "echo-wait", {"topic": "sdk"})
            )
            folder = base / "echo-wait" / source
            seal = json.loads((folder / "submit.json").read_bytes())
            response = owner.call(
                "workflow_publish",
                {
                    "run_id": source,
                    "configuration_hash": seal["configuration_hash"],
                    "ref": "workflow:echo@2",
                },
            )
            publication = folder / "publish.json"
            if publication.exists():
                require(
                    json.loads(publication.read_bytes())["hash"] == response["hash"]
                    and response["created"] is False,
                    "Publication replay changed the pinned workflow",
                )
                publication = folder / "publish-repeat.json"
            save(publication, response)
            save(
                folder / "reopened.json",
                owner.read("catalog_show", {"ref": "workflow:echo@2", "budget": 8000}),
            )
            if owner.call("run_show", {"run_id": source})["status"] != "ended":
                save(folder / "stop.json", owner.call("control_stop", {"run_id": source}))
        elif args.action == "cancel":
            with ThreadingHTTPServer(("127.0.0.1", 18921), ResearchGateway) as server:
                server.barrier = threading.Event()
                threading.Thread(target=server.serve_forever, daemon=True).start()
                try:
                    run_id = args.run_id or start_checked(
                        body.replace(b"workflow:echo@1", b"workflow:echo@2"),
                        owner,
                        author,
                        base / "cancellation",
                        {},
                    )
                    dest = base / "cancellation" / run_id
                    child = str(uuid5(UUID(run_id), "covered/delegated/1"))

                    def waiting():
                        units = list(pages(owner.read, child, "run_units", "units"))
                        return (
                            units
                            if any(
                                u["address"] == "wait" and u["status"] in ("running", "waiting")
                                for u in units
                            )
                            else None
                        )

                    save(dest / "outstanding.json", wait_for(waiting, "No outstanding child wait"))
                    save(dest / "stop.json", owner.call("control_stop", {"run_id": run_id}))
                    fresh = Client(read_profile_file(owner_path))
                    try:
                        for name, ident in (("child", child), ("parent", run_id)):

                            def ended(ident=ident):
                                v = fresh.call("run_show", {"run_id": ident})
                                return v if v["status"] == "ended" else None

                            terminal = wait_for(ended, name + " did not stop")
                            save(dest / (name + "-terminal.json"), terminal)
                            require(terminal["result"] == "stopped", name + " ended differently")
                    finally:
                        fresh.http.close()
                finally:
                    server.shutdown()
    finally:
        author.http.close()
        owner.http.close()


if __name__ == "__main__":
    main()
