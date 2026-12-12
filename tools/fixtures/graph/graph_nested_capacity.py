"""Run the chapter 12 nested-capacity arms with distinct markers and isolated leaf inputs."""

import argparse
import hashlib
import json
import os
import re
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path
from uuid import uuid4

import yaml
from tests.conformance.fixtures.graph_research_gateway import submission
from tests.conformance.fixtures.sdk_chat_gateway import Gateway, content_text
from tools.dev.runs import Client, NotReady, pages
from tools.fixtures.graph.graph_covered_fixture import start_checked
from tools.fixtures.graph.graph_map_fixture import reopen
from tools.fixtures.graph.graph_operator_fixture import OWNER
from tools.fixtures.graph.graph_research_fixture import items
from tools.fixtures.graph.graph_session import save
from tools.fixtures.graph.graph_session_two import documents
from tools.fixtures.graph.provision_catalog_fixture import OPS, Fixture, require

from mission_control.adapters.local.missionctl_profile import read_profile_file
from mission_control.domain.engine.canonical_json import hash_canonical

PORT = 18929
MODEL = "model:nested-capacity@1"
SCHEMA = "schema:nested-capacity-item@1"
KEYS = [f"i{i:02}" for i in range(1, 6)]
CASES = ("uncapped-single", "capped-single", "capped-double")


def inner_rows(item):
    return [
        {"key": key, "marker": f"{item['key']}-{item['marker']}-{key}"} for key in reversed(KEYS)
    ]


class NestedGateway(Gateway):
    def log_message(self, *args):
        pass

    def decide(self, request):
        messages = request["messages"]
        prompt = "\n".join(content_text(m["content"]) for m in messages if m["role"] == "user")
        calls = {c["id"]: c["function"] for m in messages for c in m.get("tool_calls", [])}
        if any(c["name"] == "submit_output" for c in calls.values()):
            return None
        tool = next(
            t["function"] for t in request["tools"] if t["function"]["name"] == "submit_output"
        )
        name = tool["parameters"]["properties"]["output"]["enum"][0]
        if name in ("rows", "left", "right"):
            payload = json.JSONDecoder().raw_decode(prompt.split("Input payload:\n", 1)[1])[0]
            return submission(
                name, inner_rows(payload) if name == "rows" else f"{name}|{payload['marker']}"
            )
        replies = {}
        for m in messages:
            if m["role"] != "tool" or m["tool_call_id"] not in calls:
                continue
            call = calls[m["tool_call_id"]]
            if call["name"] == "read_file":
                path = json.loads(call["arguments"])["file_path"]
                text = content_text(m["content"])
                text = re.sub(r"(?m)^\s*\d+\s*[:\t]\s?", "", text)
                text = re.sub(r"^@@ lines [^\n]+@@\r?\n", "", text)
                replies[path] = json.loads(text)
        values = {}
        for binding, path in re.findall(r"File (left|right|summaries): (\S+)", prompt):
            if path not in replies:
                return "read_file", {"file_path": path}
            values[binding] = replies[path]
        if not values:
            raise ValueError("A nested reducer requires its named projection files")
        return submission(name, hash_canonical(values))


def manifest(source, case, originals):
    document = yaml.safe_load(source)
    flow = document["workflow"]
    flow["environment"].update(model=MODEL, provider="provider:deep_agents@0.7.43")
    if case != "uncapped-single":
        flow["environment"]["max_sessions"] = 3
    fan, read = flow["stages"]
    inner, summarize = fan["body"]
    fan.update(max_items=len(originals), over=originals)
    workers = ["left", "right"] if case == "capped-double" else ["left"]
    seed = {
        "key": "enumerate",
        "kind": "agent",
        "instruction": "Build the five keyed rows for the supplied outer member.",
        "inputs": [{"name": "payload", "from": "item", "placement": "inline"}],
        "outputs": [{"name": "rows", "form": "collection", "schema": SCHEMA, "max_bytes": 1024}],
    }
    stages = []
    for name in workers:
        stages.append(
            {
                "key": name,
                "kind": "agent",
                "instruction": "Submit the supplied item's marker with the root name.",
                "inputs": [{"name": "payload", "from": "item", "placement": "inline"}],
                "outputs": [
                    {"name": name, "form": "text", "media_type": "text/plain", "max_bytes": 96}
                ],
            }
        )
    inner.update(over="enumerate.rows", max_items=5, body=stages, stagger=False)
    summarize["inputs"] = [
        {"name": name, "from": "fan.results." + name, "placement": "file"} for name in workers
    ]
    summarize["outputs"][0].update(name="summary", max_bytes=80)
    read["inputs"] = [{"name": "summaries", "from": "fan.results.summary", "placement": "file"}]
    read["outputs"][0].update(max_bytes=80)
    fan["body"] = [seed, inner, summarize]
    return yaml.safe_dump(document, sort_keys=False).encode()


def verify(fresh, root, run_id, case, originals):
    units = list(pages(fresh.read, run_id, "run_units", "units"))
    save(root / "units.json", units)
    names = ["left", "right"] if case == "capped-double" else ["left"]
    require(
        all(u["status"] == "accepted" and u["attempt"] == 1 for u in units),
        "Unsettled or repeated unit",
    )
    agents = [u for u in units if u["kind"] == "agent"]
    events = sorted(
        (v, change) for u in agents for v, change in ((u["admitted_at"], 1), (u["settled_at"], -1))
    )
    active = peak = 0
    for _, delta in events:
        active += delta
        peak = max(peak, active)
    require(active == 0 and (case == "uncapped-single" or peak <= 3), "Session ceiling exceeded")
    addresses = {r["address"]: r for r in units}
    revision, rows = reopen(fresh, run_id, "fan", "results")
    require(
        [r["key"] for r in rows] == sorted(x["key"] for x in originals), "Outer original ordering"
    )
    observed = []
    markers = {row["key"]: row for row in originals}
    for index, outer in enumerate(rows):
        key = outer["key"]
        prefix = f"fan/item:{key}"
        expected = {r["key"]: r["marker"] for r in inner_rows(markers[key])}
        inner_addr = prefix + "/fan"
        _, statuses = reopen(fresh, run_id, inner_addr, "results")
        require([s["key"] for s in statuses] == KEYS, "Inner original ordering")
        projected = {}
        for name in names:
            _, projection = reopen(fresh, run_id, inner_addr, "results." + name)
            projected[name] = projection
            expected_items = [
                {"key": k, "status": "accepted", "value": f"{name}|{expected[k]}"} for k in KEYS
            ]
            require(
                projection["items"] == expected_items, "Wrong branch marker in named projection"
            )
            for row in statuses:
                leaf = f"{inner_addr}/item:{row['key']}/{name}"
                unit = addresses[leaf]
                actual = row["outputs"][name]
                body = f"{name}|{expected[row['key']]}"
                require(
                    unit["definition_address"] == f"fan/fan/{name}"
                    and unit["parent_address"] == inner_addr
                    and actual["address"] == leaf
                    and actual["hash"] == "sha256:" + hashlib.sha256(body.encode()).hexdigest(),
                    "Incorrect concrete origin or output hash",
                )
                if index in (0, len(rows) - 1) and row["key"] == KEYS[0]:
                    rev, data = reopen(fresh, run_id, leaf, name)
                    require(
                        rev["revision_id"] == actual["revision_id"] and data == body,
                        "Exact leaf failed reopen",
                    )
        _, summary = reopen(fresh, run_id, prefix + "/read_inner", "summary")
        require(
            summary == hash_canonical(projected),
            "Inner reader consumed different named projections",
        )
        observed.append({"key": key, "status": "accepted", "value": summary})
    _, summaries = reopen(fresh, run_id, "fan", "results.summary")
    require(summaries["items"] == observed, "Outer summary lost a marker")
    final, answer = reopen(fresh, run_id, "read", "out")
    require(answer == hash_canonical({"summaries": summaries}), "Fresh root output differs")
    proof = {
        "run": run_id,
        "case": case,
        "outer": len(rows),
        "inner": len(rows) * len(KEYS),
        "parallel_roots": len(names),
        "leaves": len(rows) * len(KEYS) * len(names),
        "agent_attempts": len(agents),
        "session_peak": peak,
        "final_live": active,
        "owner_scopes": sorted({r["owner_scope"] for r in units}),
        "outer_revision": revision,
        "final": final,
        "observed_summaries": observed,
        "report": answer,
    }
    save(root / "independent-reader.json", proof)
    return proof


def compare(directory):
    """Combine independently reopened runs and count overlapping paired leaf attempts."""
    arms = {}
    cases = [(case, directory / case) for case in CASES]
    if (directory / "guarded/uncapped-single").is_dir():
        cases.append(("guarded-uncapped-single", directory / "guarded/uncapped-single"))
    for case, area in cases:
        receipts = list(area.glob("*/independent-reader.json"))
        require(len(receipts) == 1, f"Expected one verified {case} arm")
        path = receipts[0]
        proof = json.loads(path.read_bytes())
        units = json.loads((path.parent / "units.json").read_bytes())
        by_address = {u["address"]: u for u in units}
        actual_sessions = sorted(
            (moment, delta, unit["address"])
            for unit in units
            if unit["kind"] == "agent"
            for moment, delta in ((unit["session_started_at"], 1), (unit["settled_at"], -1))
        )
        live = set()
        peak_witness = []
        for _, delta, address in actual_sessions:
            if delta == 1:
                live.add(address)
            else:
                live.remove(address)
            if len(live) > len(peak_witness):
                peak_witness = sorted(live)
        paired = [u for u in units if u["definition_address"] == "fan/fan/right"]
        concurrent_pairs = 0
        for right in paired:
            left = by_address[right["address"].rsplit("/", 1)[0] + "/left"]
            both_started = max(left["session_started_at"], right["session_started_at"])
            first_settled = min(left["settled_at"], right["settled_at"])
            concurrent_pairs += both_started < first_settled
        arms[case] = {
            key: proof[key]
            for key in (
                "run",
                "outer",
                "inner",
                "leaves",
                "parallel_roots",
                "agent_attempts",
                "session_peak",
                "final_live",
                "report",
            )
        }
        arms[case].update(
            declared_max_sessions=None if "uncapped-single" in case else 3,
            started_session_peak=len(peak_witness),
            started_session_witness=peak_witness,
            paired_members=len(paired),
            overlapping_pairs=concurrent_pairs,
            independent_reader=path.relative_to(directory).as_posix(),
        )
        capacity = path.parent / "drive-capacity.json"
        if capacity.is_file():
            records = json.loads(capacity.read_bytes())
            arms[case]["peaks"] = {
                name: value["peak"]
                for name, value in records.items()
                if isinstance(value, dict) and "peak" in value
            }
            arms[case]["drive_capacity"] = capacity.relative_to(directory).as_posix()
    require(
        all(arm["outer"] == 20 and arm["inner"] == 100 for arm in arms.values()),
        "Expanded nested qualification requires twenty by five members",
    )
    require(arms["capped-double"]["paired_members"] == 100, "Missing a second concrete root")
    if "guarded-uncapped-single" in arms:
        recorded = json.loads((directory / "guarded/physical-capacity.json").read_bytes())
        peaks = arms["guarded-uncapped-single"]["peaks"]
        require(
            peaks["measured_target"]
            == peaks["measured_all_work_on_process"]
            == recorded["override_slots"]
            and peaks["measured_target"] > 4,
            "No direct uncapped witness above four at the installed worker limit",
        )
    save(directory / "register.json", arms)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--case", choices=CASES, action="append")
    parser.add_argument("--size", type=int, default=20)
    parser.add_argument("--resume", help="Resume the recorded run of the selected arm")
    parser.add_argument("--compare", action="store_true", help="Combine the three verified arms")
    args = parser.parse_args()
    if args.compare:
        compare(args.out)
        return
    if args.resume and len(args.case or ()) != 1:
        parser.error("--resume requires one --case")
    f = Fixture(OWNER, None, {}, "s2-nested-" + uuid4().hex[:8] + "-")
    pub = f.mint(
        "publisher",
        "publisher",
        "pins",
        [],
        ["schema:nested-capacity-item", "model:nested-capacity"],
    )
    auth = f.mint(
        "author",
        "agent",
        "author",
        OPS,
        [
            "model:nested-capacity",
            "schema:nested-capacity-item",
            "transfer_profile:standard",
            "provider:deep_agents",
        ],
    )
    model = {
        **items()["model:research-synthesis@1"],
        "model": "nested-capacity",
        "base_url": f"http://127.0.0.1:{PORT}/v1",
    }
    schema = {
        "document": {
            "type": "object",
            "additionalProperties": False,
            "required": ["key", "marker"],
            "properties": {
                "key": {"type": "string", "enum": KEYS},
                "marker": {"type": "string", "maxLength": 64},
            },
        }
    }
    for ref, body in ((MODEL, model), (SCHEMA, schema)):
        pin = f.call(
            "publisher", "catalog_put", {"document": json.dumps({"ref": ref, "body": body})}
        )
        save(args.out / ("pin-" + ref.split(":")[0] + ".json"), pin)
    save(args.out / "profiles.json", {"publisher": pub, "author": auth})
    owner = Client(read_profile_file(OWNER))
    author = Client(read_profile_file(Path(auth["profile_file"])))
    fresh = Client(read_profile_file(OWNER))
    source = documents(Path(os.environ["DEV_SPECS_DIR"]) / "issues/notes/graph-sessions")[
        "map-nested"
    ]
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "atlas-source.yaml").write_bytes(source)
    try:
        with ThreadingHTTPServer(("127.0.0.1", PORT), NestedGateway) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                for case in args.case or CASES:
                    originals = [
                        {"key": f"o{i:02}", "marker": uuid4().hex[:12]}
                        for i in reversed(range(1, args.size + 1))
                    ]
                    area = args.out / case
                    run_id = args.resume or start_checked(
                        manifest(source, case, originals), owner, author, area, {}
                    )
                    root = area / run_id
                    if args.resume:
                        originals = json.loads((root / "originals.json").read_bytes())
                    else:
                        save(root / "originals.json", originals)
                    print("started", case, run_id, flush=True)
                    deadline = time.monotonic() + 5400
                    while time.monotonic() < deadline:
                        try:
                            status = fresh.call("run_show", {"run_id": run_id})
                        except NotReady:
                            time.sleep(2)
                            continue
                        if status["status"] == "ended" or status["waiting"].get("person", 0):
                            break
                        time.sleep(2)
                    save(root / "terminal.json", status)
                    require(status.get("accepted") is True, "Nested run did not accept")
                    proof = verify(fresh, root, run_id, case, originals)
                    print(case, proof["leaves"], proof["session_peak"], flush=True)
            finally:
                server.shutdown()
    finally:
        for client in (owner, author, fresh):
            client.http.close()


if __name__ == "__main__":
    main()
