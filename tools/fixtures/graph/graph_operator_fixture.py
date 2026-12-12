"""Run the named chapter 12 operator carriers through the scoped coordinator workflow."""

import argparse
import json
import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from http.server import ThreadingHTTPServer
from pathlib import Path
from uuid import uuid4

from tests.conformance.fixtures.graph_chat_gateway import submit
from tests.conformance.fixtures.sdk_chat_gateway import Gateway, content_text
from tools.dev.runs import Client, pages
from tools.fixtures.graph.graph_research_fixture import closed
from tools.fixtures.graph.graph_research_fixture import items as research_items
from tools.fixtures.graph.graph_session import ROOT, launch, save
from tools.fixtures.graph.graph_session_two import check, documents
from tools.fixtures.graph.provision_catalog_fixture import OPS, Fixture, require
from tools.fixtures.graph.reopen_graph_handoff import reopen

from mission_control.adapters.local.missionctl_profile import read_profile_file
from mission_control.domain.catalog.operator_item import operator_item
from mission_control.domain.engine.operator_contracts import CONTRACTS

PORT = 18923
OWNER = ROOT / "deployments/local/.generated/profile/.missionctl/belllabs-local.json"
ROW = {"id": "a", "claim": "X", "position": "supports", "evidence_ids": ["E1"]}
CLAIM = {"claim": "X", "position": "supports", "evidence_ids": ["E1"], "support": 1}
EXPECTED = {
    "validate": {"valid": [ROW]},
    "assert": {"passed": True},
    "coverage_check": {"missing": ["Y"]},
    "agreement_check": {"agree": True},
    "select": {"rows": [{"claim": "X"}]},
    "filter": {"rows": [ROW]},
    "sort": {"rows": [ROW]},
    "top_k": {"rows": [ROW]},
    "template": {"text": "Claim X"},
    "concat": {"rows": []},
    "join": {"rows": [{"left": ROW, "right": ROW}]},
    "coalesce": {"value": "X"},
    "normalize": {"rows": [ROW]},
    "dedupe": {"rows": [ROW]},
    "group_by": {"groups": [{"key": "X", "rows": [ROW]}]},
    "count_support": {"claims": [CLAIM]},
    "vote": {"winner": "supports"},
    "select_best": {"best": CLAIM},
    "packetize": {"packets": [{"key": "a", "rows": [ROW]}]},
    "diff": {"changes": [{"op": "replace", "path": "/claim", "before": "X", "after": "Y"}]},
    "script": {"rows": [ROW]},
}


def items():
    common = research_items()
    finding, claim = (common[f"schema:{n}@1"]["document"] for n in ("finding", "claim"))
    text = {"type": "string"}
    nullable = {"type": ["string", "null"]}
    group = closed(key=text, rows={"type": "array", "items": finding})
    schemas = {
        "fixture_facts": closed(ok={"type": "boolean"}),
        "boolean": {"type": "boolean"},
        "string_list": {"type": "array", "items": text},
        "nullable_string": nullable,
        "claim_only": closed(claim=text),
        "finding_lists": {"type": "array", "items": {"type": "array", "items": finding}},
        "joined_finding": closed(
            left={**finding, "type": ["object", "null"]},
            right={**finding, "type": ["object", "null"]},
        ),
        "choices": {"type": "array", "items": nullable},
        "finding_group": group,
        "finding_packet": group,
        "nullable_claim": {**claim, "type": ["object", "null"]},
        "change_row": {
            **closed(op=text, path=text, before={}, after={}),
            "required": ["op", "path"],
        },
    }
    model = {
        **common["model:research-synthesis@1"],
        "base_url": f"http://127.0.0.1:{PORT}/v1",
        "model": "operator-carrier",
    }
    return (
        {operator_item(n)["ref"]: operator_item(n)["body"] for n in CONTRACTS}
        | {f"schema:{name}@1": {"document": body} for name, body in schemas.items()}
        | {"model:operator-carrier@1": model}
    )


def seed(out):
    f = Fixture(OWNER, None, {}, "s2-ops-" + uuid4().hex[:8] + "-")
    bodies = items()
    families = [r.split("@")[0] for r in bodies]
    profiles = (
        json.loads((out / "profiles.json").read_bytes()) if (out / "profiles.json").exists() else {}
    )
    if profiles:
        f.profiles["publisher"] = Path(profiles["publisher"]["profile_file"])
    else:
        profiles["publisher"] = f.mint("publisher", "publisher", "publisher", [], families)
    grants = [
        *families,
        "model:scripted",
        "provider:deep_agents",
        "schema:finding",
        "schema:claim",
        "transfer_profile:standard",
    ]
    if "author" not in profiles:
        profiles["author"] = f.mint("author", "agent", "author", OPS, grants)
    save(out / "profiles.json", profiles)
    first = {}
    for phase in ("first", "repeat"):
        rows = {}
        for ref, body in bodies.items():
            reply = f.call(
                "publisher", "catalog_put", {"document": json.dumps({"ref": ref, "body": body})}
            )
            rows[ref] = reply
            if phase == "repeat":
                require(reply["hash"] == first[ref]["hash"], f"Seed moved for {ref}")
            save(out / f"seed-{phase}.json", rows)
        first = rows


def instruction_values(text):
    found = re.search(r"Submit these named values\.\s*", text)
    if not found:
        raise ValueError("Missing carrier seed instruction")
    remaining = text[found.end() :]
    fields = {}
    while match := re.match(r"\s*(\w+) = ", remaining):
        remaining = remaining[match.end() :]
        value, offset = json.JSONDecoder().raw_decode(remaining)
        fields[match[1]] = value
        remaining = remaining[offset:]
    return fields


class OperatorGateway(Gateway):
    def log_message(self, *args):
        pass

    def decide(self, request):
        messages = request["messages"]
        text = "\n".join(
            content_text(m["content"]) for m in messages if m["role"] in {"system", "user"}
        )
        fields = instruction_values(text)
        sent = {
            json.loads(c["function"]["arguments"]).get("output")
            for m in messages
            for c in m.get("tool_calls", [])
            if c["function"]["name"] == "submit_output"
        }
        for key, value in fields.items():
            if key not in sent:
                return submit(key, value)
        return None


def run(args, docs, name, stamp, *, arm=None, replacement=None, expected_rows=None, refusal=None):
    carrier = "operator-" + name
    case = carrier if arm is None else carrier + "-" + arm
    installed = (
        (replacement or docs[carrier])
        .replace(b"provider:deep_agents@1", b"provider:deep_agents@0.7.43")
        .replace(b"model:scripted@1", b"model:operator-carrier@1")
    )
    profiles = json.loads((args.out / "profiles.json").read_bytes())
    author = Client(read_profile_file(Path(profiles["author"]["profile_file"])))
    owner = Client(read_profile_file(OWNER))
    folder = args.out / stamp / case
    try:
        check(author, docs[carrier], folder, "source")
        reply = check(author, installed, folder, "installed")
        require(
            reply.get("outcome") == "passed",
            str([(r["code"], r["where"], r.get("reason")) for r in reply.get("refusals", [])]),
        )
        try:
            launch(
                argparse.Namespace(out=args.out / stamp, owner=OWNER, inputs={}, holds=None),
                author,
                case,
                reply,
                installed,
            )
        except RuntimeError:
            if refusal is None:
                raise
        dest = next(p for p in folder.iterdir() if p.is_dir())
        units = json.loads((dest / "units.json").read_bytes())
        compute = next(u for u in units if u["address"] == "compute")
        if refusal is not None:
            require(
                compute["status"] == "rejected" and compute["first_model_call_at"] is None,
                str(compute),
            )
            faults = [
                entry
                for entry in pages(owner.read, dest.name, "run_entries", "entries")
                if entry["kind"] == "fault" and entry["address"].startswith("compute/")
            ]
            save(folder / "fault-entries.json", faults)
            require(
                any(
                    e["facts"].get("code") == "OPERATOR_INVALID"
                    and refusal in e["facts"].get("reason", "")
                    for e in faults
                ),
                "Missing typed operator diagnostic",
            )
            receipt = {
                "carrier": carrier,
                "arm": arm,
                "run": dest.name,
                "compute": compute,
                "refusal": refusal,
            }
            save(folder / "receipt.json", receipt)
            return {"case": case, "status": "passed", "receipt": str(folder / "receipt.json")}
        require(
            compute["status"] == "accepted"
            and compute["session_started_at"] is None
            and compute["first_model_call_at"] is None,
            str(compute),
        )
        verified = {}
        for key, expected in (expected_rows or EXPECTED[name]).items():
            revision, text = reopen(owner, dest.name, "compute", key)
            value = text if name == "template" else json.loads(text)
            require(value == expected, f"Value mismatch for {name}.{key}: {value!r}")
            verified[key] = {"expected": expected, "actual": value, "revision": revision}
        receipt = {"carrier": case, "run": dest.name, "compute": compute, "results": verified}
        save(folder / "receipt.json", receipt)
        return {"case": case, "status": "passed", "receipt": str(folder / "receipt.json")}
    except Exception as error:
        save(folder / "failure.json", {"error": str(error)})
        return {
            "case": case,
            "status": "failed",
            "evidence": str(folder / "failure.json"),
            "error": str(error),
        }
    finally:
        owner.http.close()
        author.http.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["seed", "run"])
    parser.add_argument("--case", default="validate", choices=["all", *CONTRACTS])
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.action == "seed":
        seed(args.out)
        return
    packet = Path(os.environ["DEV_SPECS_DIR"]) / "issues/notes/graph-sessions"
    docs = documents(packet)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    names = list(CONTRACTS) if args.case == "all" else [args.case]
    with ThreadingHTTPServer(("127.0.0.1", PORT), OperatorGateway) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with ThreadPoolExecutor(max_workers=3) as pool:
                rows = []
                for row in pool.map(lambda n: run(args, docs, n, stamp), names):
                    print(row, flush=True)
                    rows.append(row)
                    save(args.out / stamp / "register.json", rows)
        finally:
            server.shutdown()
    require(all(r["status"] == "passed" for r in rows), "Carrier receipts incomplete")


if __name__ == "__main__":
    main()
