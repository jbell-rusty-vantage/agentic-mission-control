"""Run the effect-receipt atlas carrier against an installed disposable coordinator and worker."""

import argparse
import difflib
import hashlib
import json
import os
import re
import socket
import sqlite3
import threading
import time
from contextlib import ExitStack, closing
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import yaml
from tests.conformance.fixtures.graph_chat_gateway import submit
from tests.conformance.fixtures.sdk_chat_gateway import Gateway, content_text
from tools.dev.runs import Client, pages
from tools.fixtures.graph.graph_operator_fixture import OWNER
from tools.fixtures.graph.graph_session import ROOT, save
from tools.fixtures.graph.graph_session_two import check
from tools.fixtures.graph.provision_catalog_fixture import OPS, Fixture, require
from tools.fixtures.graph.reopen_graph_handoff import reopen

from mission_control.adapters.local.missionctl_profile import read_profile_file

PORT = 18941
TARGET = "fixture-publish"
MODEL = "model:effect-receipt-reader@1"
FIELDS = ("key", "operation_id", "destination")


class Publication(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def answer(self, value):
        body = json.dumps(value).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if self.path != "/publish":
            return self.send_error(404)
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        key = self.headers["Idempotency-Key"]
        require(request["key"] == key, "Header and body key differ")
        with closing(sqlite3.connect(self.server.db)) as db, db:
            db.execute("INSERT INTO calls VALUES ('POST',?)", (key,))
            stored = db.execute(
                "SELECT confirmation FROM operations WHERE key=?", (key,)
            ).fetchone()
            if stored:
                self.answer(json.loads(stored[0]))
                return None
            confirmation = {
                "state": "confirmed",
                "key": key,
                "input_hash": request["input_hash"],
                "operation_id": uuid4().hex,
                "destination": "publication/" + uuid4().hex,
            }
            db.execute(
                "INSERT INTO operations VALUES (?,?,?)",
                (key, json.dumps(request), json.dumps(confirmation)),
            )
        self.connection.shutdown(socket.SHUT_RDWR)
        self.connection.close()
        return None

    def do_GET(self):
        url = urlsplit(self.path)
        if url.path != "/publish":
            return self.send_error(404)
        key = parse_qs(url.query).get("key", [None])[0]
        require(key and key == self.headers.get("Idempotency-Key"), "Wrong probe key")
        with closing(sqlite3.connect(self.server.db)) as db, db:
            db.execute("INSERT INTO calls VALUES ('GET',?)", (key,))
            stored = db.execute(
                "SELECT confirmation FROM operations WHERE key=?", (key,)
            ).fetchone()
        if self.server.arm == "inconclusive" or stored is None:
            self.answer({"key": key, "state": "unknown"})
        else:
            self.answer(json.loads(stored[0]))
        return None


class Reader(Gateway):
    def log_message(self, *args):
        pass

    def decide(self, request):
        messages = request["messages"]
        names = {c["id"]: c["function"]["name"] for m in messages for c in m.get("tool_calls", [])}
        replies = {
            names[m["tool_call_id"]]: content_text(m["content"])
            for m in messages
            if m["role"] == "tool" and m["tool_call_id"] in names
        }
        if "submit_output" in replies:
            return None
        outputs = next(
            t["function"] for t in request["tools"] if t["function"]["name"] == "submit_output"
        )
        if outputs["parameters"]["properties"]["output"]["enum"] == ["report"]:
            return submit("report", "Publish the fixture report.")
        prompt = "\n".join(content_text(m["content"]) for m in messages if m["role"] == "user")
        if "open_reference" not in replies:
            handle = re.search(r"Reference confirmation: (\S+)", prompt)
            require(handle is not None, "The receiving turn did not get a reference")
            save(self.server.folder / "reader-grant.json", {"prompt": prompt, "handle": handle[1]})
            return "open_reference", {"reference": handle[1]}
        opened = json.loads(replies["open_reference"])
        receipt = json.loads(opened["content"])
        save(self.server.folder / "reader-open.json", opened)
        return submit("out", json.dumps({key: receipt[key] for key in FIELDS}, sort_keys=True))


def provision(out, legacy):
    version = "1" if legacy else "2"
    ref = "effect:fixture_publish@" + version
    target = {"transport": "http_idempotent", "target": TARGET}
    if not legacy:
        target.update(result="receipt", status_probe=True)
    model = yaml.safe_load(
        (
            ROOT
            / "tests/acceptance/data/08_agent_configuration/sdk_gateway/items/model"
            / "release-gateway@1.yaml"
        ).read_bytes()
    )["body"]
    model.update(model="effect-receipt-reader", base_url=f"http://127.0.0.1:{PORT}/v1")
    fixture = Fixture(OWNER, None, {}, "effect-" + uuid4().hex[:8] + "-")
    families = [MODEL.split("@", maxsplit=1)[0], ref.split("@")[0]]
    fixture.mint("publisher", "publisher", "pins", [], families)
    author = fixture.mint(
        "author",
        "agent",
        "author",
        OPS,
        [*families, "provider:deep_agents", "model:scripted", "transfer_profile:standard"],
    )
    save(out / "author.json", author)
    for pin, body in ((MODEL, model), (ref, target)):
        reply = fixture.call(
            "publisher", "catalog_put", {"document": yaml.safe_dump({"ref": pin, "body": body})}
        )
        save(
            out / ("item-" + pin.split(":")[0] + ".json"),
            {"ref": pin, "body": body, "reply": reply},
        )
    return ref, Path(author["profile_file"])


def start(author, person, source, ref, folder):
    check(author, source, folder, "source")
    body = (
        source.replace(b"provider:deep_agents@1", b"provider:deep_agents@0.7.43")
        .replace(b"model:scripted@1", MODEL.encode())
        .replace(b"effect:fixture_publish@1", ref.encode())
    )
    (folder / "manifest.diff").write_text(
        "".join(
            difflib.unified_diff(
                source.decode().splitlines(True),
                body.decode().splitlines(True),
                "atlas",
                "installed",
            )
        )
    )
    checked = check(author, body, folder, "installed")
    require(checked.get("outcome") == "passed", str(checked.get("refusals", checked)))
    sealed = author.call(
        "launch_submit",
        {"workflow_id": checked["workflow_id"], "lock_hash": checked["lock"]["hash"], "inputs": {}},
        body,
    )
    save(folder / "submit.json", sealed)
    run = sealed["run_id"]
    plan = person.call("launch_plan", {"run_id": run})
    approval = person.call("launch_approval", {"approval_id": sealed["approval_id"]})
    save(folder / "plan.json", plan)
    save(folder / "approval-display.json", approval)
    keys = ("configuration_hash", "plan_hash", "renderer_version")
    require(
        approval["state"] == "pending"
        and all(approval[k] == plan[k] for k in keys)
        and all(plan[k] == sealed[k] for k in keys[:2]),
        "Displayed plan moved",
    )
    save(
        folder / "approve.json",
        person.call(
            "launch_approve",
            {k: plan[k] for k in keys} | {"approval_id": sealed["approval_id"], "answer": "yes"},
        ),
    )
    save(folder / "start.json", person.call("launch_start", {"run_id": run}))
    return run


def verify(folder, run, arm):
    with closing(sqlite3.connect(folder / "target.sqlite")) as db:
        records = [
            (json.loads(a), json.loads(b))
            for a, b in db.execute("SELECT request,confirmation FROM operations")
        ]
        operations = [confirmation for _, confirmation in records]
        calls = list(db.execute("SELECT method,key FROM calls ORDER BY rowid"))
    save(folder / "target-read.json", {"operations": operations, "calls": calls})
    fresh = Client(read_profile_file(OWNER))
    try:
        units = list(pages(fresh.read, run, "run_units", "units"))
        entries = list(pages(fresh.read, run, "run_entries", "entries"))
        save(folder / "units.json", units)
        save(folder / "entries.json", entries)
        state = fresh.call("run_show", {"run_id": run})
        save(folder / "outcome.json", state)
        require(len(operations) == 1, "Expected one independently observed target operation")
        confirmation = operations[0]
        seed_revision, seed_text = reopen(fresh, run, "seed", "report")
        request = records[0][0]
        require(
            request["run_id"] == run
            and request["address"] == "send"
            and request["inputs"] == {"report": seed_text},
            "Target received a different report",
        )
        canonical = json.dumps(
            request["inputs"], sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode()
        require(
            "sha256:" + hashlib.sha256(canonical).hexdigest() == confirmation["input_hash"],
            "Effect input digest differs",
        )
        require(
            calls == [("POST", confirmation["key"]), ("GET", confirmation["key"])],
            f"Expected one dispatch and one original-key probe, observed {calls}",
        )
        reader = next(row for row in units if row["address"] == "reconcile")
        if arm == "inconclusive":
            effect = next(row for row in units if row["address"] == "send")
            require(
                reader["attempt"] == 0
                and not state["accepted"]
                and effect["status"] == "waiting"
                and effect["wait_detail"] == "uncertain",
                "Expected an uncertain effect and zero reader starts",
            )
            absent = fresh.call(
                "run_output",
                {
                    "run_id": run,
                    "address": "send",
                    "attempt": 1,
                    "output": "receipt",
                    "revision": 1,
                },
            )
            require(absent.get("revision") is None, "Unconfirmed receipt was exposed")
            save(
                folder / "independent-read.json",
                {"run": run, "effect": effect, "reader": reader, "absent": absent},
            )
            return
        rev, body = reopen(fresh, run, "send", "receipt")
        out, text = reopen(fresh, run, "reconcile", "out")
        opened = json.loads((folder / "reader-open.json").read_bytes())
        grant = json.loads((folder / "reader-grant.json").read_bytes())
        (start_entry,) = (
            r
            for r in entries
            if r["address"].startswith("reconcile/") and r["kind"] == "session_started"
        )
        (open_entry,) = (
            r
            for r in entries
            if r["address"].startswith("reconcile/") and r["kind"] == "input_opened"
        )
        observed = open_entry["facts"]
        require(
            observed["revision_id"] == rev["revision_id"]
            and observed["hash"] == rev["hash"] == opened["hash"]
            and observed["binding"] == "confirmation"
            and observed["placement"] == "reference"
            and observed["path"] == grant["handle"]
            and observed["workspace_generation"]
            and rev["acceptance_position"]
            < start_entry["position"]
            < open_entry["position"]
            < out["acceptance_position"],
            "Accepted receipt, workspace grant and actual open do not agree",
        )
        require(
            json.loads(body)
            == rev["stated"]["confirmation"]
            == (confirmation | {"observed_via": "probe"}),
            "Receipt lacks a confirmed original-key probe",
        )
        require(
            json.loads(body) == json.loads(opened["content"]),
            "Opened body differs from the accepted revision",
        )
        require(
            all(json.loads(body)[key] == confirmation[key] for key in FIELDS),
            "Wrong target observation",
        )
        require(
            json.loads(text) == {key: confirmation[key] for key in FIELDS} and state["accepted"],
            "Answer differs from the target receipt",
        )
        save(
            folder / "independent-read.json",
            {
                "run": run,
                "seed": seed_revision,
                "receipt": rev,
                "receiver_start": start_entry["position"],
                "open": open_entry,
                "answer": out,
                "answer_value": json.loads(text),
                "source_value": json.loads(body),
            },
        )
    finally:
        fresh.http.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--arm", choices=["confirmed", "inconclusive"], default="confirmed")
    parser.add_argument("--legacy", action="store_true")
    parser.add_argument(
        "--verify", type=Path, help="Reopen an existing arm directory using a new authorized client"
    )
    args = parser.parse_args()
    if args.verify:
        run = json.loads((args.verify / "submit.json").read_bytes())["run_id"]
        verify(args.verify, run, args.verify.name)
        return
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    folder = args.out / stamp / args.arm
    folder.mkdir(parents=True, exist_ok=False)
    print(folder, flush=True)
    try:
        ref, profile = provision(folder, args.legacy)
        packet = Path(os.environ["DEV_SPECS_DIR"]) / "issues/notes/graph-sessions"
        atlas = re.split(rb"(?m)^---[ \t]*\r?\n", (packet / "atlas.yml").read_bytes())
        (source,) = (doc for doc in atlas if doc.startswith(b"# effect-receipt |"))
        target_db = folder / "target.sqlite"
        with closing(sqlite3.connect(target_db)) as db, db:
            db.execute(
                "CREATE TABLE operations(key TEXT PRIMARY KEY, request TEXT, confirmation TEXT)"
            )
            db.execute("CREATE TABLE calls(method TEXT, key TEXT)")
        with ExitStack() as stack:
            for port, cls in [(PORT, Reader), (PORT + 1, Publication)]:
                server = stack.enter_context(ThreadingHTTPServer(("127.0.0.1", port), cls))
                server.folder, server.db, server.arm = folder, target_db, args.arm
                threading.Thread(target=server.serve_forever, daemon=True).start()
                stack.callback(server.shutdown)
            author, person = [Client(read_profile_file(path)) for path in (profile, OWNER)]
            stack.callback(author.http.close)
            stack.callback(person.http.close)
            run = start(author, person, source, ref, folder)
            print(run, flush=True)
            deadline = time.monotonic() + 100
            while time.monotonic() < deadline:
                state = person.call("run_show", {"run_id": run})
                units = list(pages(person.read, run, "run_units", "units"))
                if state["status"] == "ended" or any(
                    row["held"] or row["wait_detail"] == "uncertain" for row in units
                ):
                    break
                time.sleep(0.5)
            verify(folder, run, args.arm)
    except Exception as error:
        save(folder / "failure.json", {"error": str(error)})
        raise


if __name__ == "__main__":
    main()
