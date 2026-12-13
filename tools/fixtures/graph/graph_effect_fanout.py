"""Exercise concurrent confirmations, a lost reply, sponsor probes, and a stop in flight.

Bind fixture-parallel to http://127.0.0.1:18994/status on a disposable worker only.
This local supplier retains its operations in memory across all arms of the test.
"""

import argparse
import json
import os
import socket
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

import yaml
from tools.dev.runs import Client, Refused, pages
from tools.fixtures.graph.graph_operator_fixture import OWNER
from tools.fixtures.graph.graph_session import ROOT, save
from tools.fixtures.graph.graph_session_two import check
from tools.fixtures.graph.provision_catalog_fixture import OPS, Fixture, require
from tools.fixtures.graph.reopen_graph_handoff import reopen

from mission_control.adapters.local.missionctl_profile import read_profile_file
from mission_control.domain.engine.canonical_json import hash_canonical

REF = "effect:fixture_parallel@1"
NO_LOOKUP = "effect:fixture_no_lookup@1"


class Ledger:
    def __init__(self):
        self.lock = threading.Lock()
        self.release = threading.Event()
        self.started = threading.Event()
        self.run = None
        self.calls = []
        self.results = {}
        self.active = self.peak = 0
        self.allow = True

    def record(self, verb, key, address):
        self.calls.append(
            {
                "at": datetime.now(UTC).isoformat(),
                "key": key,
                "operation": address,
                "method": verb,
            }
        )

    def dispatch(self, data):
        address, key = data["address"], data["key"]
        with self.lock:
            require(self.run == data["run_id"], "Unbound run")
            require(hash_canonical(data["inputs"]) == data["input_hash"], "Input hash drift")
            self.record("POST", key, address)
            require(key not in self.results, "A key was sent twice")
            self.active += 1
            self.peak = max(self.active, self.peak)
            self.started.set()
        try:
            if self.arm == "stop":
                require(self.release.wait(10), "Stop test timed out")
            elif address != "joinall":
                time.sleep(0.6)
            with self.lock:
                if address == "joinall":
                    require(len(data["inputs"]) == self.width, "Join is incomplete")
                    for name, item in data["inputs"].items():
                        held = self.results[item["key"]]
                        require(held["operation_id"] == name, "Receipt belongs to a sibling")
                        require(
                            item == {**held, "observed_via": item["observed_via"]}, "Forged join"
                        )
                receipt = {
                    "state": "confirmed",
                    "key": key,
                    "input_hash": data["input_hash"],
                    "operation_id": address,
                    "destination": "loopback/" + address,
                }
                self.results[key] = receipt
                return receipt
        finally:
            with self.lock:
                self.active -= 1

    def observe(self, key):
        with self.lock:
            item = self.results.get(key)
            if item is None:
                return None
            self.record("GET", key, item["operation_id"])
            if not self.allow:
                return {**item, "input_hash": "sha256:" + "0" * 64}
            return item


class Target(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, value):
        data = json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        ledger = self.server.ledger
        size = int(self.headers.get("Content-Length", 0))
        if size <= 0 or size > 100000 or self.path != "/status":
            self.reply(400, {})
            return
        req = json.loads(self.rfile.read(size))
        if req.get("run_id") != ledger.run or req["key"] != self.headers.get("Idempotency-Key"):
            self.reply(403, {})
            return
        result = ledger.dispatch(req)
        if ledger.arm in {"probe", "unsupported"} or (
            ledger.arm == "lost" and req["address"] in {"lane0", "lane2"}
        ):
            self.close_connection = True
            self.connection.shutdown(socket.SHUT_RDWR)
            return
        self.reply(200, result)

    def do_GET(self):
        url = urlsplit(self.path)
        key = self.headers.get("Idempotency-Key")
        if url.path != "/status" or parse_qs(url.query).get("key") != [key]:
            self.reply(400, {})
            return
        value = self.server.ledger.observe(key)
        self.reply(200 if value else 404, value or {})


def setup():
    catalog = Fixture(OWNER, None, {}, "parallel-" + uuid4().hex[:8] + "-")
    families = [pin.split("@")[0] for pin in (REF, NO_LOOKUP)]
    catalog.mint("issuer", "publisher", "pins", [], families)
    for ref in (REF, NO_LOOKUP):
        body = {
            "transport": "http_idempotent",
            "target": "fixture-parallel",
            "result": "receipt",
            "status_probe": ref == REF,
        }
        catalog.call(
            "issuer", "catalog_put", {"document": yaml.safe_dump({"ref": ref, "body": body})}
        )
    author = catalog.mint(
        "author", "agent", "author", OPS, [*families, "schema:text", "transfer_profile:standard"]
    )
    return Client(read_profile_file(Path(author["profile_file"])))


def manifest(arm, width):
    lanes = ["lane" + str(n) for n in range(width)]

    def stage(key, inputs):
        return {
            "kind": "effect",
            "key": key,
            "effect": NO_LOOKUP if arm == "unsupported" else REF,
            "inputs": inputs,
            "outputs": [{"name": "confirmation", "form": "receipt"}],
        }

    stages = [stage(k, [{"name": "ticket", "from": "inputs.ticket"}]) for k in lanes]
    stages.append(stage("joinall", [{"name": k, "from": k + ".confirmation"} for k in lanes]))
    return yaml.safe_dump(
        {
            "manifest_version": 1,
            "workflow": {
                "key": "parallel-" + arm,
                "transfer": {"profile": "transfer_profile:standard@1"},
                "inputs": [{"name": "ticket", "schema": "schema:text@1"}],
                "stages": stages,
            },
        },
        sort_keys=False,
    ).encode()


def launch(author, owner, folder, ledger):
    body = manifest(ledger.arm, ledger.width)
    checked = check(author, body, folder, "workflow")
    require(checked.get("outcome") == "passed", str(checked.get("refusals"))[:500])
    seal = author.call(
        "launch_submit",
        {
            "workflow_id": checked["workflow_id"],
            "lock_hash": checked["lock"]["hash"],
            "inputs": {"ticket": uuid4().hex},
        },
        body,
    )
    run = ledger.run = seal["run_id"]
    save(folder / "submission.json", seal)
    plan = owner.call("launch_plan", {"run_id": run})
    approval = owner.call("launch_approval", {"approval_id": seal["approval_id"]})
    keys = ("configuration_hash", "plan_hash", "renderer_version")
    require(
        approval["state"] == "pending"
        and all(plan[k] == approval[k] for k in keys)
        and all(plan[k] == seal[k] for k in keys[:2]),
        "Plan changed",
    )
    owner.call(
        "launch_approve",
        {k: plan[k] for k in keys} | {"approval_id": seal["approval_id"], "answer": "yes"},
    )
    owner.call("launch_start", {"run_id": run})
    print(ledger.arm, run, flush=True)


def wait(owner, run, *, attempt=None):
    until = time.monotonic() + 120
    while time.monotonic() < until:
        view = owner.call("run_show", {"run_id": run})
        units = list(pages(owner.read, run, "run_units", "units"))
        if view["status"] == "ended":
            require(attempt is None, "An inconclusive observation should wait")
            return view, units
        if attempt is not None and any(
            u["address"] == "lane0"
            and u["status"] == "waiting"
            and u["attempt"] == attempt
            and u["wait_detail"] == "uncertain"
            for u in units
        ):
            require(
                all(u["status"] == "blocked" for u in units if u["address"] == "joinall"),
                "An uncertain result reached a consumer",
            )
            return owner.call("run_show", {"run_id": run}), units
        time.sleep(0.4)
    raise TimeoutError(run)


def refuse(client, request, code):
    try:
        client.call("control_probe_effect", request)
    except Refused as e:
        require(code in e.codes, str(e.codes))
        return code
    raise AssertionError("Unexpected authority")


def exercise(owner, author, ledger, folder, arm, width):
    ledger.arm = arm
    ledger.width = 1 if arm in {"unsupported", "probe"} else width
    ledger.allow = arm != "probe"
    launch(author, owner, folder, ledger)
    run = ledger.run
    started = time.monotonic()
    data = {}
    if arm == "stop":
        require(ledger.started.wait(40), "No handoff to stop")
        with ThreadPoolExecutor(max_workers=1) as pool:
            request = pool.submit(owner.call, "control_stop", {"run_id": run})
            time.sleep(0.25)
            ledger.release.set()
            data["stop"] = request.result(timeout=30)
    if arm in {"unsupported", "probe"}:
        view, _ = wait(owner, run, attempt=1)
        args = {"run_id": run, "address": "lane0", "position": view["position"], "attempt": 1}
        if arm == "unsupported":
            data["ineligible"] = refuse(owner, args, "TARGET_CHANGED")
            data["stop"] = owner.call("control_stop", {"run_id": run})
        else:
            data["stale"] = refuse(owner, args | {"position": 0}, "TARGET_CHANGED")
            data["wrongAttempt"] = refuse(owner, args | {"attempt": 2}, "TARGET_CHANGED")
            data["agent"] = refuse(author, args, "PERSON_ONLY")
            first = owner.call("control_probe_effect", args)
            require(owner.call("control_probe_effect", args) == first, "Repeated lookup moved")
            view, _ = wait(owner, run, attempt=2)
            ledger.allow = True
            second = owner.call(
                "control_probe_effect", args | {"position": view["position"], "attempt": 2}
            )
            require(
                first["key"] == second["key"]
                and first["original_attempt"] == second["original_attempt"] == 1,
                "A new supplier operation was minted",
            )
            data["observations"] = [first, second]
    state, units = wait(owner, run)
    elapsed = round(time.monotonic() - started, 3)
    save(folder / "run.json", state)
    save(folder / "units.json", units)
    save(folder / "requests.json", ledger.calls)
    sends = Counter(c["operation"] for c in ledger.calls if c["method"] == "POST")
    require(max(sends.values()) == 1, "A handoff was repeated")
    if arm in {"stop", "unsupported"}:
        require(
            state["result"] == "stopped" and "joinall" not in sends, "Stop let a consumer through"
        )
    else:
        require(state["accepted"] and len(sends) == ledger.width + 1, "Missing accepted operations")
        require(all(u["status"] == "accepted" for u in units), "Missing stage")
        attempts = {unit["address"]: unit["attempt"] for unit in units}
        for name in sends:
            _, body = reopen(owner, run, name, "confirmation", attempt=attempts[name])
            value = json.loads(body)
            via = value.pop("observed_via")
            require(value == ledger.results[value["key"]], "Receipt differs")
            if (arm == "lost" and name in {"lane0", "lane2"}) or (
                arm == "probe" and name == "lane0"
            ):
                require(via == "probe", "No status recovery")
        if ledger.width > 1:
            require(ledger.peak > 1, "Serial handoff")
    result = {
        "run": run,
        "arm": arm,
        "peak": ledger.peak,
        "post": sum(sends.values()),
        "get": len(ledger.calls) - sum(sends.values()),
        "seconds": elapsed,
        "result": state["result"],
        **data,
    }
    save(folder / "result.json", result)
    print(arm, state["result"], elapsed, ledger.peak, flush=True)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=UUID, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--width", type=int, choices=range(3, 13), default=6)
    parser.add_argument(
        "--arms",
        nargs="+",
        choices=("join", "lost", "probe", "unsupported", "stop"),
        default=["join", "lost", "probe", "unsupported", "stop"],
    )
    args = parser.parse_args()
    require(
        (ROOT / "deployments/local/.generated/disposable-project").read_text().strip()
        == str(args.project)
        and os.environ["COMPOSE_PROJECT_NAME"] == "mc-disposable-" + str(args.project),
        "Disposable only",
    )
    args.out.mkdir(parents=True, exist_ok=False)
    owner = Client(read_profile_file(OWNER))
    author = setup()
    with ThreadingHTTPServer(("127.0.0.1", 18994), Target) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            results = []
            for i, arm in enumerate(args.arms):
                server.ledger = Ledger()
                folder = args.out / f"{i:02}-{arm}"
                results.append(exercise(owner, author, server.ledger, folder, arm, args.width))
            save(args.out / "results.json", results)
        finally:
            server.shutdown()
            thread.join(5)
            owner.http.close()
            author.http.close()


if __name__ == "__main__":
    main()
