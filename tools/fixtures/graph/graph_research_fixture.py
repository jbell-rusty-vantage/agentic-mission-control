"""Chapter 13 §9.1 catalog and independent, bounded revision reader."""

import base64
import hashlib
import json
import threading
import time
from http.server import ThreadingHTTPServer
from uuid import uuid4

import yaml
from tests.conformance.fixtures.graph_research_gateway import ResearchGateway
from tools.dev.runs import Client, NotReady, check_evidence, evidence, pages, read_body
from tools.fixtures.graph.graph_session import ROOT, save
from tools.fixtures.graph.provision_catalog_fixture import OPS, Fixture, require

from mission_control.adapters.local.missionctl_profile import read_profile_file


def closed(**properties):
    return {
        "type": "object",
        "additionalProperties": False,
        "required": list(properties),
        "properties": properties,
    }


def items():
    text = {"type": "string", "minLength": 1}
    strings = {"type": "array", "items": text}
    count = {"type": "integer", "minimum": 0}
    schemas = {
        "rs1-sdk-key": closed(key={"type": "string", "enum": ["a", "b", "c"]}),
        "finding": closed(
            id=text,
            claim=text,
            position={"type": "string", "enum": ["supports", "disputes"]},
            evidence_ids=strings,
        ),
        "gaps": closed(missing=strings),
        "failure": closed(index=count, path={"type": "string"}, reason=text),
        "claim": closed(claim=text, position=text, evidence_ids=strings, support=count),
    }
    model = yaml.safe_load(
        (
            ROOT
            / "tests/acceptance/data/08_agent_configuration/sdk_gateway/items/model"
            / "release-gateway@1.yaml"
        ).read_bytes()
    )["body"]
    return {f"schema:{name}@1": {"document": doc} for name, doc in schemas.items()} | {
        "model:research-synthesis@1": {
            **model,
            "model": "research-synthesis",
            "base_url": "http://127.0.0.1:18921/v1",
        }
    }


def provision(out, owner):
    f = Fixture(owner, None, {}, "s2-" + uuid4().hex[:8] + "-")
    bodies = items()
    families = [ref.split("@")[0] for ref in bodies]
    authors = [
        *families,
        "provider:deep_agents",
        "transfer_profile:standard",
        "model:scripted",
        "schema:text",
        "operator:validate",
        "operator:count_support",
    ]
    profiles = {
        "publisher": f.mint("publisher", "publisher", "publisher", [], families),
        "author": f.mint("author", "agent", "author", OPS, authors),
    }
    save(out / "profiles.json", profiles)
    pins = {}
    for label in ("first", "repeat"):
        rows = {}
        for ref, body in bodies.items():
            try:
                row = f.call(
                    "publisher", "catalog_put", {"document": json.dumps({"ref": ref, "body": body})}
                )
            except RuntimeError as error:
                if "ITEM_VERSION_EXISTS" not in str(error):
                    raise
                row = f.call("owner", "catalog_show", {"ref": ref})
                require(
                    row["admitted"] and yaml.safe_load(row["body"]) == body,
                    "Different admitted pin " + ref,
                )
            rows[ref] = row["hash"]
        save(out / ("seed-" + label + ".json"), rows)
        if label == "repeat":
            require(rows == pins, "Catalog pins changed on repeated seed")
        pins = rows


def reopen(owner, run_id, out):
    client = Client(read_profile_file(owner))
    try:
        units = list(pages(client.read, run_id, "run_units", "units"))
        unit = next(row for row in units if row["address"] == "integrate")
        args = {
            "run_id": run_id,
            "address": "integrate",
            "attempt": unit["attempt"],
            "output": "synthesis",
            "revision": 1,
        }
        revision = client.read("run_output", args)["revision"]
        slices = [
            client.read("run_output_body", args | {"offset": offset, "limit": 65536})
            for offset in (0, 65536)
        ]
        data = b"".join(base64.b64decode(s["data_base64"], validate=True) for s in slices)
        digest = hashlib.sha256(data).hexdigest()
        require(
            revision.get("acceptance_position") is not None
            and all(
                s["revision_ref"] == revision["revision_id"] and s["hash"] == revision["hash"]
                for s in slices
            )
            and [s["next_offset"] for s in slices] == [65536, None]
            and revision["hash"] == "sha256:" + digest,
            "Exact accepted revision did not match both ranges",
        )
        require(
            len(data) == 70054
            and digest == "39c18b3b549310d4494cf0b57daa82d79ea0c0791c322423b823fbcedee00ad6",
            "Synthesis bytes differ",
        )
        dest = out / "02-research-to-synthesis" / run_id
        from tools.fixtures.graph.reopen_graph_handoff import reopen as read_exact

        smaller = {}
        for address, name in (
            ("plan", "sdks"),
            ("check", "valid"),
            ("check", "failures"),
            ("merge", "claims"),
            ("research", "results.gaps"),
        ):
            ref, body = read_exact(client, run_id, address, name)
            smaller[f"{address}.{name}"] = {"revision": ref, "value": json.loads(body)}
        expected_gaps = {
            "items": [
                {"key": key, "status": "accepted", "value": {"missing": []}} for key in ("a", "b")
            ]
            + [{"key": "c", "status": "failed", "reason": "repair_exhausted"}]
        }
        require(
            smaller["research.results.gaps"]["value"] == expected_gaps, "Failure projection differs"
        )
        require(smaller["plan.sdks"]["value"] == [{"key": k} for k in "cab"], "Launch keys differ")
        require(
            [r["id"] for r in smaller["check.valid"]["value"]] == ["a1", "b1", "b2"]
            and smaller["check.failures"]["value"] == [],
            "Validator outputs differ",
        )
        claims = {r["position"]: r for r in smaller["merge.claims"]["value"]}
        require(
            [(claims[p]["support"], claims[p]["evidence_ids"]) for p in ("supports", "disputes")]
            == [(2, ["E1", "E2"]), (1, ["E3"])],
            "Distinct evidence counts differ",
        )
        entries = list(
            pages(client.read, run_id, "run_entries", "entries", limit=100, budget=32000)
        )
        opens = [
            e
            for e in entries
            if e["kind"] == "input_opened" and e["address"].startswith("integrate/")
        ]
        claims_revision = smaller["merge.claims"]["revision"]
        require(
            any(
                e["facts"].get("revision_id") == claims_revision["revision_id"]
                and e["facts"].get("hash") == claims_revision["hash"]
                and e["facts"].get("binding") == "claims"
                and e["facts"].get("placement") == "file"
                for e in opens
            ),
            "Synthesis did not open the exact accepted claims revision",
        )
        attempts = [
            e for e in entries if e["kind"] == "tool_call" and e["address"].startswith("integrate/")
        ]
        notes = []
        for entry in attempts:
            if entry.get("body"):
                observed = json.loads(read_body(client, run_id, entry["address"]))
                args = observed.get("arguments", {})
                if args.get("file_path") == "/notes.md":
                    require(
                        args.get("content") == "Deduplicated E1; c not searched"
                        and observed.get("result") == "Updated file /notes.md",
                        "Notes write differs",
                    )
                    notes.append({"entry": entry["address"], "observed": observed})
        require(len(notes) == 1, "Expected one worker notes-file write")
        deliveries = []
        for entry in entries:
            if (
                entry["kind"] == "message"
                and entry["facts"].get("role") == "system"
                and entry["address"].startswith("integrate/")
                and entry.get("body")
            ):
                content = read_body(client, run_id, entry["address"]).decode()
                if "Input gaps:\n" in content:
                    delivered, _ = json.JSONDecoder().raw_decode(
                        content.split("Input gaps:\n", 1)[1]
                    )
                    require(
                        delivered == expected_gaps, "Inline delivery differs from map projection"
                    )
                    deliveries.append(
                        {
                            "entry": entry["address"],
                            "position": entry["position"],
                            "gaps": delivered,
                        }
                    )
        require(len(deliveries) == 1, "Expected one runtime message with the exact inline gaps")
        save(
            dest / "independent-reader.json",
            {
                "revision": revision,
                "ranges": [{k: v for k, v in s.items() if k != "data_base64"} for s in slices],
                "sha256": digest,
                "sources": smaller,
                "opened": opens,
                "inline_delivery": deliveries,
                "notes_write": notes,
            },
        )
        (dest / "synthesis.md").write_bytes(data)
    finally:
        client.http.close()


def run(out, owner_path, author, case, body, reply, *, gateway=ResearchGateway, port=18921):
    require(reply.get("outcome") == "passed", str(reply.get("refusals")))
    topic = {
        "parallel-roots": {},
        "parallel-swarm": {"topic": "OpenAI SDK release evidence"},
        "echo": {"topic": uuid4().hex},
        "covered-call": {},
        "02-research-to-synthesis": {"topic": "OpenAI SDK release evidence"},
    }[case]
    owner = Client(read_profile_file(owner_path))
    with ThreadingHTTPServer(("127.0.0.1", port), gateway) as server:
        server.barrier = threading.Event()
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            seal = author.call(
                "launch_submit",
                {
                    "workflow_id": reply["workflow_id"],
                    "lock_hash": reply["lock"]["hash"],
                    "inputs": topic,
                },
                body,
            )
            run_id = seal["run_id"]
            dest = out / case / run_id
            save(dest / "submit.json", seal)
            save(dest / "inputs.json", topic)
            plan = owner.call("launch_plan", {"run_id": run_id})
            approval = owner.call("launch_approval", {"approval_id": seal["approval_id"]})
            signed = {k: plan[k] for k in ("configuration_hash", "plan_hash", "renderer_version")}
            require(
                approval["state"] == "pending" and all(approval[k] == v for k, v in signed.items()),
                "Displayed approval differs",
            )
            save(dest / "plan.json", plan)
            save(
                dest / "approve.json",
                owner.call(
                    "launch_approve", signed | {"approval_id": seal["approval_id"], "answer": "yes"}
                ),
            )
            save(dest / "start.json", owner.call("launch_start", {"run_id": run_id}))
            print(run_id, flush=True)
            last = None
            trace = []
            deadline = time.monotonic() + 160
            while time.monotonic() < deadline:
                try:
                    view = owner.call("run_show", {"run_id": run_id})
                    units = list(pages(owner.read, run_id, "run_units", "units"))
                except NotReady:
                    time.sleep(0.4)
                    continue
                states = {u["address"]: u["status"] for u in units}
                if states != last:
                    trace.append({"position": view["position"], "units": units})
                    save(dest / "unit-trace.json", trace)
                    last = states
                if (
                    case == "parallel-roots"
                    and sum(s in ("running", "admitted") for s in states.values()) >= 3
                ):
                    server.barrier.set()
                if any(
                    "item:b" in address.split("/") and state == "accepted"
                    for address, state in states.items()
                ):
                    server.barrier.set()
                if view["status"] == "ended" or any(u["held"] for u in units):
                    break
                time.sleep(0.2)
            save(dest / "run.json", view)
            evidence(owner, run_id, dest / "execution", case, None)
            require(not check_evidence(dest / "execution"), "Independent evidence digest mismatch")
            require(view.get("accepted") is True, f"Run {run_id} did not accept")
            if case == "02-research-to-synthesis":
                reopen(owner_path, run_id, out)
            return run_id
        finally:
            server.barrier.set()
            server.shutdown()
            owner.http.close()
