"""Provision and exercise independent packet judges on the parallel-swarm atlas carrier."""

import argparse
import json
import os
import re
import threading
from datetime import UTC, datetime
from http.server import ThreadingHTTPServer
from pathlib import Path
from uuid import uuid4

import yaml
from tests.conformance.fixtures.graph_research_gateway import ResearchGateway, submission
from tests.conformance.fixtures.loop_chat_gateway import judged_submit
from tests.conformance.fixtures.sdk_chat_gateway import content_text
from tools.dev.runs import Client, pages
from tools.fixtures.graph.graph_operator_fixture import OWNER
from tools.fixtures.graph.graph_research_fixture import items, run
from tools.fixtures.graph.graph_session import save
from tools.fixtures.graph.graph_session_two import check, documents
from tools.fixtures.graph.provision_catalog_fixture import OPS, Fixture, require
from tools.fixtures.graph.reopen_graph_handoff import reopen

from mission_control.adapters.local.missionctl_profile import read_profile_file

PORT = 18927
CASE = "parallel-swarm"
PINS = {"worker": "model:swarm-research@3", "judge": "model:swarm-assessment@3"}


def provision(out, source):
    model = items()["model:research-synthesis@1"]
    f = Fixture(OWNER, None, {}, "s2-swarm-" + uuid4().hex[:8] + "-")
    pub = f.mint(
        "publisher", "publisher", "publisher", [], [ref.split("@")[0] for ref in PINS.values()]
    )
    grants = set(
        re.findall(
            r"(?:schema|operator|model|rubric|provider|transfer_profile):[a-z0-9_-]+",
            source.decode(),
        )
    )
    grants.update(ref.split("@")[0] for ref in PINS.values())
    author = f.mint("author", "agent", "author", OPS, sorted(grants))
    save(out / "profiles.json", {"publisher": pub, "author": author})
    first = {}
    for arm in ("first", "repeat"):
        pins = {}
        for role, ref in PINS.items():
            port = PORT if role == "worker" else PORT + 1
            body = {
                **model,
                "model": "swarm-" + role,
                "base_url": f"http://127.0.0.1:{port}/v1",
                "vendor": "fixture-" + role,
                "family": "scripted-" + role,
            }
            pins[ref] = f.call(
                "publisher", "catalog_put", {"document": json.dumps({"ref": ref, "body": body})}
            )
        if arm == "repeat":
            require(
                all(v["hash"] == pins[k]["hash"] for k, v in first.items()),
                "Swarm fixture seed changed",
            )
        first = pins
        save(out / ("seed-" + arm + ".json"), pins)


class SwarmGateway(ResearchGateway):
    def decide(self, request):
        expected_route = "swarm-worker" if self.server.server_port == PORT else "swarm-judge"
        if request["model"] != expected_route:
            raise ValueError("Model route is not served by this fixture endpoint")
        messages = request["messages"]
        tools = {t["function"]["name"]: t["function"] for t in request["tools"]}
        outputs = tools["submit_output"]["parameters"]["properties"]["output"]["enum"]
        if outputs not in (["verdict"], ["report"]):
            return super().decide(request)
        calls = {c["id"]: c["function"] for m in messages for c in m.get("tool_calls", ())}
        if any(c["name"] == "submit_output" for c in calls.values()):
            return None
        human = "\n".join(content_text(m["content"]) for m in messages if m["role"] == "user")
        if outputs == ["verdict"]:
            if request["model"] != "swarm-judge":
                raise ValueError("Packet opened by the wrong evaluator")
            subject = json.JSONDecoder().raw_decode(human.split("Input subject:\n", 1)[1])[0]
            rows = subject["rows"]
            supported = all(r["claim"] == "X" and r["evidence_ids"] for r in rows)
            score = 80 if supported else 0
            return judged_submit(
                "verdict", {"accepted": supported, "score": score, "progress": False}, messages
            )
        opened = {}
        for m in messages:
            if m["role"] != "tool" or m["tool_call_id"] not in calls:
                continue
            c = calls[m["tool_call_id"]]
            if c["name"] == "read_file":
                path = json.loads(c["arguments"])["file_path"]
                text = re.sub(r"(?m)^\s*\d+\s*[:\t]\s?", "", content_text(m["content"]))
                if text.startswith("@@ lines "):
                    text = text.split("\n", 1)[1]
                opened[path] = json.loads(text)
        inputs = {}
        for binding in ("ranked", "verdicts", "coverage", "judged"):
            path = re.search(r"File " + binding + r": (\S+)", human)[1]
            if path not in opened:
                return "read_file", {"file_path": path}
            inputs[binding] = opened[path]
        claims = inputs["ranked"]
        gaps = [row["key"] for row in inputs["coverage"] if row["status"] == "failed"]
        votes = [r["value"] for r in inputs["judged"]["items"] if r["status"] == "accepted"]
        if len(votes) != len(inputs["verdicts"]) or not all(v["accepted"] for v in votes):
            raise ValueError("Pending packet assessment")
        lines = [
            f"{r['claim']} {r['position']} ({r['support']}): " + ", ".join(r["evidence_ids"])
            for r in claims
        ]
        lines += [
            "Missing: " + ", ".join(gaps),
            "Independent packet scores: " + ", ".join(str(v["score"]) for v in votes),
        ]
        return submission("report", "\n".join(lines))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["seed", "check", "run", "reopen"])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--run-id")
    args = parser.parse_args()
    docs = documents(Path(os.environ["DEV_SPECS_DIR"]) / "issues/notes/graph-sessions")
    source = docs[CASE]
    if args.action == "seed":
        provision(args.out, source)
        return
    if args.action == "reopen":
        verify(args.out, args.run_id)
        return
    profiles = json.loads((args.out / "profiles.json").read_bytes())
    author = Client(read_profile_file(Path(profiles["author"]["profile_file"])))
    dest = args.out / "checks" / datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    try:
        check(author, source, dest, "source")
        installed = (
            source.replace(b"provider:deep_agents@1", b"provider:deep_agents@0.7.43")
            .replace(b"model:scripted@1", PINS["worker"].encode())
            .replace(b"model:scripted-judge@1", PINS["judge"].encode())
        )
        check(author, installed, dest, "pins")
        manifest = yaml.safe_load(installed)
        previous = next(i for i in manifest["workflow"]["inputs"] if i["name"] == "last_report")
        # The declared previous.report export is text. Keep its authored file placement.
        previous["form"] = "text"
        stages = {s["key"]: s for s in manifest["workflow"]["stages"]}
        # Consume verdict contents separately from packet status/provenance wrappers.
        bindings = stages["integrate"]["inputs"]
        bindings.append({"name": "judged", "from": "judges.results.verdict"})
        for binding in bindings:
            binding["placement"] = "file"
        stages["judges"]["body"][0]["inputs"][0]["placement"] = "inline"
        body = yaml.safe_dump(manifest, sort_keys=False).encode()
        reply = check(author, body, dest, "with-verdict-values")
        require(
            reply.get("outcome") == "passed",
            str([(r["code"], r["where"], r["why"]) for r in reply.get("refusals", [])]),
        )
        if args.action == "run":
            before = set((args.out / CASE).iterdir()) if (args.out / CASE).exists() else set()
            with ThreadingHTTPServer(("127.0.0.1", PORT + 1), SwarmGateway) as assessor:
                threading.Thread(target=assessor.serve_forever, daemon=True).start()
                try:
                    run(args.out, OWNER, author, CASE, body, reply, gateway=SwarmGateway, port=PORT)
                finally:
                    assessor.shutdown()
            (product,) = set((args.out / CASE).iterdir()) - before
            verify(args.out, product.name)
    finally:
        author.http.close()


def verify(out, run_id):
    owner = Client(read_profile_file(OWNER))
    try:
        units = list(pages(owner.read, run_id, "run_units", "units"))
        judges = [u for u in units if u["kind"] == "agent" and u["address"].endswith("/judge")]
        require(
            len(judges) == 2
            and all(u["first_model_call_at"] and u["status"] == "accepted" for u in judges),
            "Missing independent packet judge",
        )
        results = {}
        for unit, name in [
            ("research", "results"),
            ("check", "valid"),
            ("normalize", "rows"),
            ("dedupe", "rows"),
            ("count", "claims"),
            ("pack", "packets"),
            ("rank", "rows"),
            *((u["address"], "verdict") for u in judges),
            ("judges", "results.verdict"),
            ("integrate", "report"),
        ]:
            revision, body = reopen(owner, run_id, unit, name)
            results[f"{unit}.{name}"] = {
                "revision": revision,
                "value": body if unit == "integrate" else json.loads(body),
            }
        expected = (
            "X supports (2): E1, E2\nX disputes (1): E3\n"
            "Missing: c\nIndependent packet scores: 80, 80"
        )
        require(results["integrate.report"]["value"] == expected, "Independent synthesis differs")
        dest = out / CASE / run_id
        save(
            dest / "independent-reader.json", {"run": run_id, "judges": judges, "results": results}
        )
        (dest / "report.txt").write_text(expected, encoding="utf-8")
    finally:
        owner.http.close()


if __name__ == "__main__":
    main()
