"""Run the Session 1 activation carriers through check, approval and real workers."""

import argparse
import hashlib
import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer
from pathlib import Path
from uuid import uuid4

import yaml
from tests.conformance.fixtures.graph_chat_gateway import submit
from tests.conformance.fixtures.sdk_chat_gateway import Gateway, content_text
from tools.dev.runs import Client, check_evidence, evidence, pages, read_body
from tools.fixtures.graph.graph_session import ROOT, catalog, checked_reply, documents, save
from tools.fixtures.graph.provision_catalog_fixture import OPS, Fixture, require

from mission_control.adapters.local.missionctl_profile import read_profile_file

# Each barrier waits for a committed unit disposition, polled by a separate owner client.
HOLDS = {
    "join-all": {"c": {"a": "accepted", "b": "accepted"}},
    "join-any": {"a": {"collector": "started"}, "c": {"collector": "started"}},
    "join-first": {"b": {"collector": "started"}, "c": {"collector": "started"}},
    "join-settled": {"c": {"a": "accepted", "b": "accepted"}},
    "join-group": {"c": {"a": "accepted", "b": "accepted"}},
    "join-quorum-keep": {"a": {"b": "accepted"}, "c": {"collector": "started"}},
    "join-quorum-retire": {"b": {"collector": "started"}, "c": {"a": "accepted"}},
    "fail-fast": {"independent": {"bad": "failed"}},
}

VARIANTS = {
    "join-quorum-impossible": "join-quorum-keep",
    "join-settled-person": "join-settled",
    "predicate-true": "binding-optional",
    "predicate-false": "binding-optional",
    "predicate-unknown": "binding-optional",
    "optional-present": "binding-optional",
    "place-inline-oversize": "place-inline",
    "input-required-absent": "binding-optional",
    "input-present-empty": "binding-optional",
    "input-present-null": "binding-optional",
    "input-null-nonnullable": "binding-optional",
    "input-utf8-oversize": "binding-optional",
    "input-optional-absent": "binding-optional",
}


def carrier_of(case):
    return VARIANTS.get(
        case, case.removesuffix("-fallback").removesuffix("-impossible").removesuffix("-off")
    )


class ActivationGateway(Gateway):
    def log_message(self, *args):
        pass

    def decide(self, request):
        case, stage = request["model"].removeprefix("graph-activation-").split(".", 1)
        barrier = self.server.barriers.get((case, stage))
        if barrier and not barrier.wait(100):
            raise ValueError("Scripted barrier timed out")
        if (
            (case.startswith("on_fail") and stage == "produce")
            or (case.startswith("fail-fast") and stage == "bad")
            or (case == "join-group-impossible" and stage == "c")
            or (case == "join-quorum-impossible" and stage in ("b", "c"))
        ):
            raise ValueError("Intentional terminal fixture fault")
        messages = request["messages"]
        human = "\n".join(content_text(m["content"]) for m in messages if m["role"] == "user")
        calls = {
            call["id"]: call["function"]["name"]
            for m in messages
            for call in m.get("tool_calls", [])
        }
        replies = {
            calls[m["tool_call_id"]]: content_text(m["content"])
            for m in messages
            if m["role"] == "tool" and m["tool_call_id"] in calls
        }
        if case == "sdk-landscape":
            if stage == "plan":
                return (
                    submit("brief", {"deep": True, "depth": 3, "vendors": ["acme"]})
                    if "submit_output" not in replies
                    else None
                )
            if stage.startswith("scan"):
                return (
                    submit("sdks", {"sdk_count": 1, "sdks": [{"name": "acme", "version": "1"}]})
                    if "submit_output" not in replies
                    else None
                )
            if stage == "merge":
                submitted = [
                    json.loads(call["function"]["arguments"])["output"]
                    for m in messages
                    for call in m.get("tool_calls", ())
                    if call["function"]["name"] == "submit_output"
                ]
                if "report" not in submitted:
                    return submit("report", "One SDK, acme version 1.")
                if "stats" not in submitted:
                    return submit(
                        "stats",
                        {
                            "stat_total": 1,
                            "coverage": 1,
                            "top_vendor": "acme",
                            "has_beta": False,
                            "vendors": ["acme"],
                        },
                    )
                return None
            if stage == "audit" and "submit_output" not in replies:
                if "write_file" not in replies:
                    return "write_file", {
                        "file_path": "/audit.md",
                        "content": "Verified the SDK table.\n" + human,
                    }
                return submit("findings", "/audit.md")
        if "submit_output" in replies:
            return None
        if case.startswith("on_reject") and stage == "produce":
            return submit("out", {"invalid": True})
        if case in ("join-settled", "join-settled-person") and stage == "c":
            return submit("out", {"invalid": True})
        if stage == "investigate" and case.startswith("place-"):
            return submit("findings", {"accepted": True, "progress": True, "score": 70})
        if stage == "read" and case.startswith("place-"):
            if case == "place-file":
                if "read_file" not in replies:
                    return "read_file", {"file_path": re.search(r"File score: (\S+)", human)[1]}
                value = re.search(r"\b70\b", replies["read_file"])[0]
            elif case == "place-reference":
                if "open_reference" not in replies:
                    return "open_reference", {
                        "reference": re.search(r"Reference score: (\S+)", human)[1]
                    }
                value = json.loads(replies["open_reference"])["content"]
            else:
                value = human.split("Input score:\n", 1)[1].splitlines()[0]
            return submit("out", value)
        return submit("out", stage + " received " + human)


def authored(doc, case):
    carrier = carrier_of(case)
    workflow = doc["workflow"]
    if case == "03-sdk-scan-baseline":
        workflow["environment"]["model"] = "model:scripted@3.0"
        return
    workflow["environment"]["provider"] = "provider:deep_agents@0.7.43"
    workflow["environment"]["model"] = "model:scripted@1"
    if case.startswith("input-"):
        workflow["inputs"] = [
            {
                "name": "probe",
                "form": "text",
                "schema": "schema:text@4.1" if case == "input-present-null" else "schema:text@1",
                "max_bytes": 512,
                "required": case != "input-optional-absent",
            }
        ]
    for stage in workflow["stages"]:
        name = stage["key"]
        if case.startswith("input-") and name == "read":
            stage["inputs"] = [
                {
                    "name": "probe",
                    "from": "inputs.probe",
                    "placement": "inline",
                    "required": case != "input-optional-absent",
                }
            ]
        if case == "join-quorum-impossible":
            workflow["fail_fast"] = False
        if case.startswith("predicate-"):
            if name == "b":
                stage["outputs"][0].pop("media_type", None)
                stage["outputs"][0].update(
                    form="structured",
                    schema="schema:check_result@1",
                    facts=[{"name": "accepted", "pointer": "/accepted", "type": "boolean"}],
                )
            if name == "read":
                stage["when"] = {"true": "true", "false": "false", "unknown": "b.accepted"}[
                    case.split("-")[-1]
                ]
        if case == "place-inline-oversize" and name == "read":
            stage["inputs"][0]["needs"]["max_bytes"] = 2_000_000
        if case == "place-inline-oversize" and name == "investigate":
            stage["outputs"][0]["max_bytes"] = 2_000_000
        model = "graph-activation-" + case + "." + name
        number = int(hashlib.sha256(model.encode()).hexdigest()[:12], 16)
        ref = f"model:scripted@2.{number}"
        stage.setdefault("environment", {})["model"] = ref
        if case.endswith("-fallback") or case == "optional-present":
            for route in stage.get("routes", []):
                for branch in route["branches"]:
                    branch["when"] = "false"
        yield ref, model
    if carrier == "fail-fast" and case.endswith("-off"):
        workflow["fail_fast"] = False


def read_hold(owner, author, run_id, unit, finish):
    request = {"run_id": run_id, "address": unit["address"], "attempt": unit["attempt"]}

    def read(client, fields):
        return client.http.post(
            "/v1/reads/run_hold", json=fields, headers={"MC-Request-Id": uuid4().hex}
        )

    def decide(fields):
        """The answer's receipt, or its first refusal (U23: a failure is a refusal)."""
        envelope = owner.http.post(
            "/v1/acts/control_answer", json=fields, headers={"MC-Request-Id": uuid4().hex}
        ).json()
        return envelope["reply"]["receipt"] if envelope.get("reply") else envelope["refusals"][0]

    current = read(owner, request).json()["reply"]["receipt"]
    require(
        current["state"] == "pending" and current["choices"] == ["final_fail"],
        "No versioned terminal request",
    )
    other = read(author, request)
    require(
        other.status_code >= 400 or other.json()["reply"]["receipt"]["state"] == "unavailable",
        "Scoped agent could read a person's terminal request",
    )
    wrong_attempt = read(owner, {**request, "attempt": unit["attempt"] + 1}).json()["refusals"][0]
    require(wrong_attempt["code"] == "TARGET_UNAVAILABLE", "Request leaked across attempts")
    choice = {
        "request_ref": current["request_ref"],
        "choice": "final_fail",
        "version": current["version"],
    }
    stale = decide({**choice, "version": current["version"] + 1})
    require(stale.get("code") == "ACT_INVALID", "Unseen request version accepted")
    proof = {
        "request": request,
        "presented": current,
        "other_actor_http": other.status_code,
        "wrong_attempt": wrong_attempt,
        "wrong_version": stale,
    }
    if finish:
        result = decide(choice)
        require(result["state"] == "answered", "Current scoped person decision refused")
        require(decide(choice) == result, "Identical terminal decision was not idempotent")
        after = read(owner, request).json()["reply"]["receipt"]
        require(after["answer_ref"] == result["answer_ref"], "Answered hold did not reopen")
        proof.update(answer=result, reopened=after)
    return proof


def run(args, case, server, packet, profiles):
    carrier = carrier_of(case)
    folder = args.out / carrier / case / uuid4().hex
    folder.mkdir(parents=True)
    require(case not in server.cases, "Duplicate arm")
    server.cases.add(case)
    doc = yaml.safe_load(packet[carrier])
    owner = Client(read_profile_file(args.owner))
    author = Client(read_profile_file(Path(profiles["author"]["profile_file"])))
    publisher = Fixture(args.owner, None, {}, "s1-")
    publisher.profiles["publisher"] = Path(profiles["publisher"]["profile_file"])
    meta = {
        "carrier": carrier,
        "arm": case,
        "status": "unrun",
        "folder": str(folder),
        "source_sha256": hashlib.sha256(packet[carrier]).hexdigest(),
        "roles": ["publisher", "author", "owner"],
        "provider": "deep_agents@0.7.43",
    }
    gates = {} if case == "join-quorum-impossible" else HOLDS.get(carrier, {})
    try:
        for stage in gates:
            server.barriers[(case, stage)] = threading.Event()
        seed = []
        if case == "input-present-null":
            schema = {"ref": "schema:text@4.1", "body": {"document": {"type": ["string", "null"]}}}
            text_publisher = Fixture(args.owner, None, {}, "s1-null-")
            profile = args.owner.parent / "belllabs-local-publisher-s1-null-values.json"
            if profile.exists():
                text_publisher.profiles["publisher"] = profile
                text_publisher.profile("publisher", "publisher")
            else:
                text_publisher.mint("publisher", "publisher", "values", [], ["schema:text"])
            row = text_publisher.call(
                "publisher", "catalog_put", {"document": yaml.safe_dump(schema)}
            )
            seed.append({"ref": row["ref"], "hash": row["hash"]})
        for ref, model in authored(doc, case):
            body = {**server.model, "model": model, "base_url": f"http://127.0.0.1:{args.port}/v1"}
            row = publisher.call(
                "publisher", "catalog_put", {"document": yaml.safe_dump({"ref": ref, "body": body})}
            )
            seed.append({"ref": row["ref"], "hash": row["hash"]})
        save(folder / "seed.json", seed)
        body = yaml.safe_dump(doc, sort_keys=False).encode()
        (folder / "submitted.yaml").write_bytes(body)
        (folder / "source.yaml").write_bytes(packet[carrier])
        request_id = uuid4().hex
        reply = author.http.post(
            "/v1/acts/workflow_compose",
            headers={"MC-Request-Id": request_id},
            files={
                "manifest": ("manifest.yaml", body),
                "request": (None, "{}", "application/json"),
            },
        ).json()
        checked = checked_reply(reply)
        save(folder / "check.json", {"request_id": request_id, "reply": checked})
        meta["manifest_hash"] = checked.get("manifest_hash")
        if checked.get("outcome") != "passed":
            meta.update(status="blocked", first_divergence=checked.get("refusals", reply))
            return meta
        meta["lock_hash"] = checked["lock"]["hash"]
        inputs = {}
        if case in ("03-sdk-scan-baseline", "sdk-landscape"):
            inputs["topic"] = "agent SDK versions"
        if case == "sdk-landscape":
            inputs["scope"] = {"deep": True, "depth": 3, "vendors": ["acme"]}
        if case == "input-present-empty":
            inputs["probe"] = ""
        elif case in ("input-present-null", "input-null-nonnullable"):
            inputs["probe"] = None
        elif case == "input-utf8-oversize":
            inputs["probe"] = "é" * 257
        fields = {
            "workflow_id": checked["workflow_id"],
            "lock_hash": meta["lock_hash"],
            "inputs": inputs,
        }
        request_id = uuid4().hex
        submitted = author.http.post(
            "/v1/acts/launch_submit",
            headers={"MC-Request-Id": request_id},
            files={
                "manifest": ("manifest.yaml", body),
                "request": (None, json.dumps(fields), "application/json"),
            },
        )
        if submitted.status_code != 200:
            response = submitted.json()
            save(
                folder / "submit-refused.json",
                {"request_id": request_id, "request": fields, "reply": response},
            )
            meta.update(status="blocked", first_divergence=response.get("refusals", response))
            return meta
        seal = submitted.json()["reply"]
        run_id = meta["run"] = seal["run_id"]
        save(folder / "submit.json", seal)
        plan = owner.call("launch_plan", {"run_id": run_id})
        approval = owner.call("launch_approval", {"approval_id": seal["approval_id"]})
        keys = ("configuration_hash", "plan_hash", "renderer_version")
        require(
            approval["state"] == "pending" and all(plan[k] == approval[k] for k in keys),
            "Changed approval",
        )
        save(folder / "plan.json", plan)
        save(
            folder / "approve.json",
            owner.call(
                "launch_approve",
                {k: plan[k] for k in keys} | {"approval_id": seal["approval_id"], "answer": "yes"},
            ),
        )
        save(folder / "start.json", owner.call("launch_start", {"run_id": run_id}))
        print(case, run_id, flush=True)
        deadline = time.monotonic() + args.timeout
        witnesses = {}
        while time.monotonic() < deadline:
            units = list(pages(owner.read, run_id, "run_units", "units"))
            by = {u["address"]: u for u in units}
            for stage, conditions in gates.items():
                if stage in witnesses or stage not in by:
                    continue
                if all(
                    k in by and (by[k]["attempt"] > 0 if v == "started" else by[k]["status"] == v)
                    for k, v in conditions.items()
                ):
                    witnesses[stage] = {
                        "units": units,
                        "position": owner.call("run_show", {"run_id": run_id})["position"],
                    }
                    server.barriers[(case, stage)].set()
            view = owner.call("run_show", {"run_id": run_id})
            waiting = next((u for u in units if u["held"] or u["wait_reason"] == "person"), None)
            if waiting and (
                case in ("join-settled", "join-settled-person") or case.endswith("-hold")
            ):
                if "person" not in witnesses:
                    witnesses["person"] = {"units": units, "position": view["position"]}
                    hold = read_hold(owner, author, run_id, waiting, finish=case == "join-settled")
                    save(folder / "person-hold.json", hold)
                if case == "join-settled":
                    time.sleep(0.3)
                    continue
            if view["status"] == "ended" or waiting:
                break
            time.sleep(0.35)
        units = list(pages(owner.read, run_id, "run_units", "units"))
        by = {u["address"]: u for u in units}
        save(folder / "barriers.json", witnesses)
        save(folder / "units.json", units)
        save(folder / "run.json", view)
        entries = list(pages(owner.read, run_id, "run_entries", "entries", limit=100, budget=32000))
        projection = []
        for row in entries:
            if row["kind"] in ("plan_delivered", "input_opened", "message", "tool_call"):
                # Only public tool messages and engine openings are evidence of transfer.
                if row["kind"] == "message" and row["facts"].get("role") != "system":
                    continue
                info = {k: row[k] for k in ("position", "address", "kind", "facts")}
                if row.get("body"):
                    info["content"] = read_body(owner, run_id, row["address"]).decode("utf-8")
                projection.append(info)
        save(folder / "transfers.json", projection)
        evidence(owner, run_id, folder / "execution", case, None)
        require(not check_evidence(folder / "execution"), "Reopened output digest mismatch")
        meta.update(
            status="observed",
            position=view["position"],
            run_status=view["status"],
            dispositions={k: u["status"] for k, u in by.items()},
        )
        return meta
    except Exception as exc:
        meta.update(status="failed", first_divergence=str(exc))
        return meta
    finally:
        for stage in gates:
            server.barriers[(case, stage)].set()
        save(folder / "observation.json", meta)
        print(
            case,
            meta["status"],
            meta.get("first_divergence", "") if meta["status"] == "failed" else "",
            flush=True,
        )
        for client in (owner, author):
            client.http.close()


def sdk_profiles(args, profiles):
    f = Fixture(args.owner, None, {}, "s1-activation-")
    root = ROOT / "tests/tables/compiler/fixtures"
    pins = [
        root / "seed_f0/model/default@1.yaml",
        root / "seed_f0/schema/sdk-list@1.yaml",
        root / "seed_f0/check/unique_keys@1.yaml",
        root / "seed_f1/schema/sdk-stats@1.yaml",
        root / "seed_f1/schema/scan-plan@1.yaml",
        root / "seed_f1/contract_profile/sdk-list@1.yaml",
    ]
    families = [yaml.safe_load(path.read_bytes())["ref"].split("@")[0] for path in pins]
    setup = args.out / "activation-sdk-profiles.json"
    if setup.exists():
        saved = json.loads(setup.read_bytes())
        publisher, author = saved["publisher"], saved["author"]
        f.profiles["sdk-publisher"] = Path(publisher["profile_file"])
    else:

        def profile(key, role, name, operations, grants, filename):
            path = args.owner.parent / filename
            if not path.exists():
                return f.mint(key, role, name, operations, grants)
            f.profiles[key] = path
            f.profile(key, role)
            return {
                "profile_file": str(path),
                "operations": operations,
                "families": sorted(set(grants)),
            }

        publisher = profile(
            "sdk-publisher",
            "publisher",
            "publisher",
            [],
            families,
            "belllabs-local-publisher-s1-activation-publisher.json",
        )
        author = profile(
            "sdk-author",
            "agent",
            "author",
            OPS,
            families + profiles["author"]["families"],
            "belllabs-local-s1-activation-author.json",
        )
        save(setup, {"publisher": publisher, "author": author})
    f.profiles["publisher"] = Path(profiles["publisher"]["profile_file"])
    rows = []
    for path in pins:
        doc = yaml.safe_load(path.read_bytes())
        if doc["ref"] == "model:default@1":
            doc["ref"] = "model:scripted@3.0"
        try:
            key = "publisher" if doc["ref"].startswith("model:scripted@") else "sdk-publisher"
            row = f.call(key, "catalog_put", {"document": yaml.safe_dump(doc)})
        except RuntimeError as exc:
            if "ITEM_VERSION_EXISTS" not in str(exc):
                raise
            row = f.call("owner", "catalog_show", {"ref": doc["ref"]})
            require(
                row["admitted"]
                and not row["omitted"]
                and yaml.safe_load(row["body"]) == doc["body"],
                f"Existing admitted body differs for {doc['ref']}",
            )
        rows.append({"ref": row["ref"], "hash": row["hash"]})
    save(
        args.out / "activation-sdk-catalog.json",
        {"publisher": publisher, "author": author, "pins": rows},
    )
    return {**profiles, "author": author}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", nargs="+")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument(
        "--owner",
        type=Path,
        default=ROOT / "deployments/local/.generated/profile/.missionctl/belllabs-local.json",
    )
    parser.add_argument("--port", type=int, default=18898)
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--timeout", type=int, default=75)
    args = parser.parse_args()
    folder = Path(os.environ["DEV_SPECS_DIR"]) / "issues/notes/graph-sessions"
    packet = documents(folder)
    profiles = json.loads((args.out / "profiles.json").read_bytes())
    if any(case in ("03-sdk-scan-baseline", "sdk-landscape") for case in args.cases):
        profiles = sdk_profiles(args, profiles)
    with ThreadingHTTPServer(("127.0.0.1", args.port), ActivationGateway) as server:
        server.model = catalog(folder)["model:scripted@1"]
        server.cases, server.barriers = set(), {}
        threading.Thread(target=server.serve_forever, daemon=True).start()
        with ThreadPoolExecutor(args.jobs) as pool:
            rows = list(
                pool.map(lambda name: run(args, name, server, packet, profiles), args.cases)
            )
        server.shutdown()
    print(
        json.dumps(
            [
                {
                    k: v
                    for k, v in r.items()
                    if k in ("carrier", "arm", "status", "run", "dispositions")
                }
                for r in rows
            ],
            indent=2,
        )
    )
