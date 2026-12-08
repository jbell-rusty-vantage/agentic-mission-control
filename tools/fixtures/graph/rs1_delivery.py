"""Run the chapter 13 RS-1 reviewed export (01-research-to-review) through the public API.

`provision` admits the fixture catalog, the evidence card, the two publication routes and the
person on this checkout's disposable installation. `run` launches one arm on a campaign's workflow
line: B (no prior), C (prior B opened, C chosen), unchanged-C (equal bytes, new revision) and, once
the post-review fork point exists, the fork arm. Model replies come from a local scripted supplier
at the declared model boundary; Mission Control does the gating, review, freezing and delivery.
The destinations are the application receiver (`rs1_application.py`) and Knowledge Services.

From the repository root with PYTHONPATH set to it:
  python tools/fixtures/graph/rs1_delivery.py provision --campaign DIR --ks-runtime KS_RUNTIME
  python tools/fixtures/graph/rs1_application.py --database DIR/product.sqlite --token-file \
      deployments/local/.generated/rs1-product.bearer --port APP_PORT
  python tools/fixtures/graph/rs1_delivery.py run --campaign DIR --arm B|C|unchanged-C
"""

import argparse
import asyncio
import difflib
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
from datetime import UTC, datetime
from http.server import ThreadingHTTPServer
from pathlib import Path
from uuid import UUID, uuid4

import yaml
from tests.conformance.fixtures.graph_research_gateway import ResearchGateway
from tests.conformance.fixtures.loop_chat_gateway import judged_submit
from tests.conformance.fixtures.sdk_chat_gateway import content_text
from tools.dev.planes import read_env_file
from tools.dev.runs import Client
from tools.fixtures.graph.graph_covered_fixture import wait_for
from tools.fixtures.graph.graph_research_fixture import items as research_items
from tools.fixtures.graph.graph_session import save
from tools.fixtures.graph.graph_session_two import check
from tools.fixtures.graph.provision_catalog_fixture import ROOT, Fixture, require
from tools.fixtures.graph.reopen_graph_handoff import reopen
from tools.fixtures.graph.rs1_application import read_calls, read_products
from tools.fixtures.graph.rs1_people import GENERATED, SignedPage
from tools.record.paid_transcript import pages

from mission_control.adapters.local.missionctl_profile import read_profile_file
from mission_control.adapters.postgres.scope import AsyncpgLoginPool
from mission_control.adapters.postgres.wrappers.functions import update_person_catalog
from mission_control.domain.catalog.operator_item import operator_item
from mission_control.domain.engine.canonical_json import hash_canonical
from mission_control_db_contract.disposable import find_admin_url

OWNER = GENERATED / "profile/.missionctl/belllabs-local.json"
GRANTS = GENERATED / "rs1-person-grants.json"
FINDING = "E3 disputes X; include it."
A = "# SDK report\nSupports: E1 E2.\nMissing: c.\n"
B = "# SDK report\nSupports: E1 E2.\nDisputes: E3.\nMissing: c.\n"
C = B + "Checked again.\n"
U = B + "Parent edit.\n"
EXPORTED = {"B": B, "C": C, "unchanged-C": C, "fork": C}
CARD = "ai-engineer:evidence_report@2"
SCOPED = "content_type:ai-engineer__evidence_report@2"
ROUTES = {
    "effect:rs1-product@1": {"transport": "http_idempotent", "target": "rs1-product"},
    "effect:rs1-claims@1": {"transport": "http_idempotent", "target": "rs1-claims"},
}
RUBRIC = [
    "coverage",
    "attribution",
    "precision",
    "dissent",
    "scope",
    "sources",
    "gaps",
    "clarity",
    "citations",
    "relevance",
]
FAMILY = re.compile(
    rb"(?:provider|model|transfer_profile|schema|operator|contract_profile|rubric):[A-Za-z0-9_-]+(?=@)"
)


def stated(ids):
    return {
        "facets": {"topic": "sdk"},
        "assertions": ids,
        "evidence": [{"assertion": x, "span": "S" + x[1:]} for x in ids],
    }


def original():
    """The exact atlas document; its bytes (CRLF included) are the campaign's source manifest."""
    atlas = Path(os.environ["DEV_SPECS_DIR"]) / "issues/notes/graph-sessions/atlas.yml"
    split = re.split(rb"(?m)^---[ \t]*\r?\n", atlas.read_bytes())
    (body,) = (d for d in split if d.startswith(b"# 01-research-to-review |"))
    return body


def variant(source):
    return (
        source.replace(b"provider:deep_agents@1", b"provider:deep_agents@0.7.43")
        .replace(b"model:scripted@1", b"model:rs1-reviewed-writer@1")
        .replace(b"model:scripted-judge@1", b"model:rs1-reviewed-judge@1")
        .replace(b"ai-engineer:evidence_report@1", CARD.encode())
    )


def families(body):
    return {m.decode() for m in FAMILY.findall(body)} | {SCOPED.split("@", maxsplit=1)[0]}


class ScriptedModels(ResearchGateway):
    """Chapter 13 replies: 9.1 research, then A, the judge's finding, then the arm's report."""

    def decide(self, request):
        messages = request["messages"]
        tool = next(
            t["function"] for t in request["tools"] if t["function"]["name"] == "submit_output"
        )
        names = tool["parameters"]["properties"]["output"]["enum"]
        if names == ["sdks"] and (wanted := self.plan(messages)):
            return wanted
        if names not in (["report"], ["verdict"]):
            return super().decide(request)
        brief = "\n".join(
            content_text(m["content"])
            for m in messages
            if m["role"] in ("system", "user", "developer")
        )
        calls = {c["id"]: c["function"] for m in messages for c in m.get("tool_calls", [])}
        results = {
            json.loads(calls[m["tool_call_id"]]["arguments"]).get("file_path"): content_text(
                m["content"]
            )
            for m in messages
            if m["role"] == "tool"
            and m["tool_call_id"] in calls
            and calls[m["tool_call_id"]]["name"] == "read_file"
        }
        used = [c["name"] for c in calls.values()]
        if "submit_output" in used:
            return None
        for path in re.findall(r"File (?:synthesis|subject|claims): (\S+)", brief):
            if path not in results:
                return "read_file", {"file_path": path}
        if names == ["report"]:
            notes = re.search(r"Reference notes: (\S+)", brief)
            if notes and "open_reference" not in used:
                return "open_reference", {"reference": notes[1]}
            revision = FINDING in brief
            if "write_file" not in used:
                content = EXPORTED[self.server.arm] if revision else A
                return "write_file", {"file_path": "/report.md", "content": content}
            ids = ["E1", "E2", "E3"] if revision else ["E1", "E2"]
            return "submit_output", {
                "output": "report",
                "value": "/report.md",
                "stated": stated(ids),
            }
        subject = re.search(r"File subject: (\S+)", brief)
        accepted = "Disputes: E3." in results[subject[1]]
        metric = {"accepted": accepted, "score": 100 if accepted else 90, "progress": True}
        name, fields = judged_submit("verdict", metric, messages)
        for finding in fields["stated"]["assessment"]["findings"]:
            if finding["result"] == "no":
                finding["text"] = FINDING
        fields["value"] = {"accepted": accepted, "findings": [] if accepted else [FINDING]}
        return name, fields

    def plan(self, messages):
        text = "\n".join(content_text(m["content"]) for m in messages if m["role"] == "user")
        match = re.search(r"File previous: (\S+)", text)
        reads = {
            c["id"]
            for m in messages
            for c in m.get("tool_calls", [])
            if c["function"]["name"] == "read_file"
        }
        found = [
            content_text(m["content"])
            for m in messages
            if m["role"] == "tool" and m["tool_call_id"] in reads
        ]
        if match and not found:
            return "read_file", {"file_path": match[1]}
        save(
            self.server.folder / "planner-input.json",
            {"prompt": text, "file": match[1] if match else None, "read": found},
        )
        return None


class ModelServer(ThreadingHTTPServer):
    allow_reuse_address = False


def campaign_settings(campaign):
    return json.loads((campaign / "campaign.json").read_bytes())


def tenant():
    env = read_env_file(GENERATED / "local.env")
    return UUID(yaml.safe_load(Path(env["MC_INSTALLATION_FILE"]).read_bytes())["tenant"]["id"])


async def change_grants(person, wanted):
    held = set(json.loads(GRANTS.read_bytes())["families"])
    pool = AsyncpgLoginPool("mc_admin", find_admin_url(ROOT), role="mc_installation")
    try:
        result = await update_person_catalog(
            pool, tenant(), person, sorted(held), sorted(held | wanted)
        )
    finally:
        await pool.close()
    require(result in ("updated", "unchanged"), "Grant compare-and-swap: " + str(result))
    save(GRANTS, {"person": str(person), "families": sorted(held | wanted)})
    return result


def catalog(supplier_port):
    model = research_items()["model:research-synthesis@1"]
    base = {
        f"model:rs1-reviewed-{role}@1": model
        | {
            "model": "rs1-" + role,
            "vendor": "fixture-" + role,
            "family": role,
            "base_url": f"http://127.0.0.1:{supplier_port}/v1",
        }
        for role in ("writer", "judge")
    }
    verdict = {
        "type": "object",
        "additionalProperties": False,
        "required": ["accepted", "findings"],
        "properties": {
            "accepted": {"type": "boolean"},
            "findings": {"type": "array", "items": {"type": "string"}},
        },
    }
    report = {
        "fields": {
            "form": "file",
            "media_type": "text/markdown",
            "max_bytes": 131072,
            "requires": [{"judged_under": "rubric:report@1"}, {"reviewed_by_person": True}],
        },
        "candidate_registration": {"target": "effect:rs1-candidate@1", "audience": "named_judges"},
    }
    schemas = {k: v for k, v in research_items().items() if k.startswith("schema:")}
    operators = {
        operator_item(n)["ref"]: operator_item(n)["body"] for n in ("validate", "count_support")
    }
    return (
        schemas
        | operators
        | base
        | {
            "schema:fixture-verdict@1": {"document": verdict},
            "contract_profile:fixture-report@1": report,
            "rubric:report@1": {"acceptance_version": 1, "dimensions": RUBRIC},
        }
        | ROUTES
    )


def put_catalog(folder, fixture, bodies):
    pins = None
    for label in ("first", "repeat"):
        rows = {}
        for ref, body in bodies.items():
            try:
                document = json.dumps({"ref": ref, "body": body})
                row = fixture.call("publisher", "put_item", {"document": document})
            except RuntimeError as error:
                if "ITEM_VERSION_EXISTS" not in str(error):
                    raise
                row = fixture.call("owner", "show_item", {"ref": ref})
                require(
                    row["admitted"] and yaml.safe_load(row["body"]) == body, "Different pin " + ref
                )
            rows[ref] = row["hash"]
        save(folder / ("catalog-" + label + ".json"), rows)
        require(pins is None or rows == pins, "Catalog pins changed on the repeated seed")
        pins = rows


def seed_overlay(folder):
    items = ROOT / "tests/acceptance/data/typed_candidate/items"
    base = items / "content_type/ai-engineer__evidence_report@1.yaml"
    card = yaml.safe_load(base.read_bytes())["body"]
    card.update(
        key=CARD,
        requiredFacets=["topic"],
        contractProfiles=[
            "contract_profile:fixture-report@1",
            "contract_profile:fixture-export-local@1",
        ],
    )
    overlay = GENERATED / "rs1-catalog-seed"
    shutil.copytree(base.parent.parent, overlay, dirs_exist_ok=True)
    mirror = overlay / "content_type/ai-engineer__evidence_report@2.yaml"
    mirror.write_text(
        yaml.safe_dump({"ref": SCOPED, "body": card}, sort_keys=False), encoding="utf-8"
    )
    save(folder / "content-type-mirror.json", {"path": str(mirror), "ref": SCOPED, "body": card})
    return overlay


def routes(folder, ks_runtime, app_port):
    bearer = GENERATED / "rs1-product.bearer"
    if not bearer.exists():
        bearer.write_text(secrets.token_urlsafe(32), encoding="ascii")
    document = {
        "application": "ai-engineer",
        "tenant": str(tenant()),
        "targets": {
            "application/sdk-evidence-report": {
                "effect": "effect:rs1-product@1",
                "bearer_file": str(bearer),
                "url": f"http://127.0.0.1:{app_port}/publish",
            },
            "knowledge": {
                "effect": "effect:rs1-claims@1",
                "binding_file": str(ks_runtime / "admission-binding.json"),
            },
        },
    }
    path = GENERATED / "rs1-export-routes.json"
    save(path, document)
    save(
        folder / "export-routes.json",
        {k: v for k, v in document.items() if k != "targets"}
        | {
            "targets": {
                k: {f: v for f, v in t.items() if f != "bearer_file"}
                for k, t in document["targets"].items()
            }
        },
    )
    return path


def restart(settings):
    profile = GENERATED / "profile"
    env = dict(os.environ, DEV_LEDGER_DIR=str(profile), HOME=str(profile), USERPROFILE=str(profile))
    for process in ("api", "work"):
        command = [sys.executable, str(ROOT / "tools/dev/stack.py"), "restart", process]
        for key, value in settings.items():
            command += ["--set", f"{key}={value}"]
        subprocess.run(command, env=env, cwd=ROOT, check=True)


def provision(args):
    folder = args.campaign / "provision"
    folder.mkdir(parents=True, exist_ok=True)
    body = variant(original())
    for name in ("worker-binding.json", "admission-binding.json"):
        require((args.ks_runtime / name).exists(), f"KS runtime lacks {name}; serve KS first")
    bodies = catalog(args.supplier_port)
    fixture = Fixture(OWNER, None, {}, "rs1-" + uuid4().hex[:8] + "-")
    fixture.mint("publisher", "publisher", "publisher", [], [r.split("@")[0] for r in bodies])
    put_catalog(folder, fixture, bodies)
    overlay = seed_overlay(folder)
    settings = {
        "MC_SEED_DIR": overlay,
        "MC_EXPORT_BINDINGS_FILE": routes(folder, args.ks_runtime, args.app_port),
        "MC_KNOWLEDGE_BINDING_FILE": args.ks_runtime / "worker-binding.json",
    }
    restart(settings)
    save(folder / "process-settings.json", {k: str(v) for k, v in settings.items()})
    wanted = families(body) | {r.split("@")[0] for r in ROUTES}
    if GRANTS.exists():
        person = SignedPage("Ada")
        try:
            result = asyncio.run(change_grants(person.person, wanted))
        finally:
            person.http.close()
    else:
        person = SignedPage("Ada", families=wanted)
        person.http.close()
        save(GRANTS, {"person": str(person.person), "families": sorted(wanted)})
        result = "enrolled"
    save(
        folder / "person.json",
        {"person": str(person.person), "grant": result, "families": sorted(wanted)},
    )
    settings_file = args.campaign / "campaign.json"
    held = json.loads(settings_file.read_bytes()) if settings_file.exists() else {}
    save(
        settings_file,
        held
        | {
            "supplier_port": args.supplier_port,
            "app_port": args.app_port,
            "ks_runtime": str(args.ks_runtime),
        },
    )


def lock_variant(person, folder, source, body, workflow):
    check(person, source, folder, "atlas")
    (folder / "installed.yaml").write_bytes(body)
    diff = difflib.unified_diff(
        source.decode().splitlines(True), body.decode().splitlines(True), "atlas", "installed"
    )
    (folder / "installed.diff").write_bytes("".join(diff).encode())
    request_id = uuid4().hex
    fields = {"workflow_id": workflow} if workflow else {}
    response = person.http.post(
        "/v1/acts/check",
        headers={"MC-Request-Id": request_id},
        files={
            "manifest": ("manifest.yaml", body),
            "request": (None, json.dumps(fields), "application/json"),
        },
    )
    reply = response.json().get("reply") or response.json()
    save(
        folder / "check.json",
        {
            "sha256": hashlib.sha256(body).hexdigest(),
            "request_id": request_id,
            "http_status": response.status_code,
            "reply": reply,
        },
    )
    require(
        reply.get("outcome") == "passed",
        str([(r["code"], r["where"]) for r in reply.get("refusals", [])]),
    )
    return reply


def start(campaign, person, folder, checked, body):
    workflow = checked["workflow_id"]
    params = {
        "workflow_id": workflow,
        "lock_hash": checked["lock"]["hash"],
        "inputs": {"topic": "OpenAI SDK release evidence"},
    }
    receipt = person.call("submit", params, body)
    save(folder / "submit.json", receipt)
    run = receipt["run_id"]
    plan = person.call("show_launch_plan", {"run_id": run})
    display = person.call("show_approval", {"approval_id": receipt["approval_id"]})
    save(folder / "display.json", display)
    save(folder / "plan.json", plan)
    hashes = {key: plan[key] for key in ("configuration_hash", "plan_hash", "renderer_version")}
    require(
        display["state"] == "pending" and all(display[k] == v for k, v in hashes.items()),
        "Wrong displayed plan",
    )
    for key in ("configuration_hash", "plan_hash"):
        require(hashes[key] == receipt[key], "Submit hash changed")
    save(
        folder / "approve.json",
        person.call("approve", hashes | {"approval_id": receipt["approval_id"], "answer": "yes"}),
    )
    save(folder / "start.json", person.call("start", {"run_id": run}))
    settings = campaign_settings(campaign)
    if "workflow_id" not in settings:
        save(campaign / "campaign.json", settings | {"workflow_id": workflow})
    return run


def product_rows(campaign, run):
    return [row for row in read_products(campaign / "product.sqlite") if row[2]["run_id"] == run]


def finish_review(args, folder, person, run):
    report, data = reopen(person, run, "reports", "report")
    require(data == EXPORTED[args.arm], "Report differs from chapter bytes")
    packet = person.read("read_task_round", {"run_id": run, "address": "review", "round": 1})
    save(folder / "packet.json", packet)
    revisions = [r["revision_id"] for r in packet["packet"]["entries"]]
    require(report["revision_id"] in revisions and len(revisions) == 2, "Signed subjects differ")
    require(not product_rows(args.campaign, run), "Product dispatched before review")
    payload = {"revisions": revisions}
    fields = {
        "kind": "checkpoint",
        "task": run + "/review",
        "round": 1,
        "packet_hash": packet["packet_hash"],
        "decision_id": uuid4().hex,
        "purpose": "checkpoint",
        "action": "accept",
        "payload": payload,
        "result_hash": hash_canonical({"action": "accept", "payload": payload}),
    }
    act, shown = person.stage("resolve_review", fields)
    save(folder / "review-display.json", shown)
    result = person.confirm(act)
    save(folder / "decision.json", result.json())
    require(result.json()["reply"]["receipt"]["state"] == "effective", "Review refusal")
    wait_for(lambda: person.read("show_run", {"run_id": run})["accepted"], "Run not accepted", 120)
    fresh = SignedPage("Ada")
    try:
        revision, opened = reopen(fresh, run, "reports", "report")
        save(
            folder / "independent.json",
            {"revision": revision, "text": opened, "run": fresh.read("show_run", {"run_id": run})},
        )
    finally:
        fresh.http.close()
    require(revision == report and opened == data, "Historical revision changed")
    if args.arm == "unchanged-C":
        require(not product_rows(args.campaign, run), "Unchanged output dispatched to application")
        return
    ((key, receipt, request, raw),) = wait_for(
        lambda: product_rows(args.campaign, run), "Application receipt not observed", 120
    )
    require(
        revision["hash"] == receipt["hash"]
        and revision["revision_id"] == receipt["revision_id"]
        and raw == opened.encode(),
        "Application has different immutable bytes",
    )
    calls = read_calls(args.campaign / "product.sqlite", key)
    request = {k: v for k, v in request.items() if k != "body_base64"}
    save(
        folder / "application-read.json",
        {"receipt": receipt, "calls": calls, "body": raw.decode(), "request": request},
    )


def fork_arm(args, folder, person, run):
    """Signed review, prepare_fork at the review source, fork_at_point, parent edit U, choose_line.

    The operation shapes come from the builder's post-review fork source; the expected products
    are in the ledger's rs1-fork-runs/expected.json, written before this arm ran.
    """
    raise NotImplementedError(
        "The fork arm awaits the builder's durable post-review fork source and its operation shapes"
    )


def exercise(args, folder):
    source = original()
    body = variant(source)
    person = SignedPage("Ada")
    owner = Client(read_profile_file(OWNER))
    settings = campaign_settings(args.campaign)
    try:
        if args.resume:
            run = json.loads((folder / "submit.json").read_bytes())["run_id"]
            finish_review(args, folder, person, run)
            return
        workflow = settings.get("workflow_id")
        checked = lock_variant(person, folder, source, body, workflow)
        if args.check_only:
            return
        require(args.arm in ("B", "fork") or workflow, "Previous workflow ID missing")
        if args.arm == "fork":
            require(workflow, "Run B on this campaign first, so C is changed relative to B")
            fork_arm(args, folder, person, None)
        with ModelServer(("127.0.0.1", settings["supplier_port"]), ScriptedModels) as server:
            server.folder, server.arm, server.barrier = folder, args.arm, threading.Event()
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                run = start(args.campaign, person, folder, checked, body)
                print(run, flush=True)

                def ready():
                    units = list(pages(person.read, run, "list_units", "units"))
                    if any("item:b" in u["address"] and u["status"] == "accepted" for u in units):
                        server.barrier.set()
                    if any(u["held"] or u["wait_detail"] == "checkpoint_review" for u in units):
                        return units
                    return None

                save(folder / "pre-review-units.json", wait_for(ready, "Did not reach review", 180))
                if not args.defer_review:
                    finish_review(args, folder, person, run)
            finally:
                server.barrier.set()
                server.shutdown()
    finally:
        person.http.close()
        owner.http.close()


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="action", required=True)
    seed = sub.add_parser("provision", help="admit the catalog, routes and person on this stack")
    seed.add_argument("--campaign", type=Path, required=True)
    seed.add_argument(
        "--ks-runtime", type=Path, required=True, help="KS runtime with its binding files"
    )
    seed.add_argument("--app-port", type=int, default=19693)
    seed.add_argument("--supplier-port", type=int, default=18983)
    run = sub.add_parser("run", help="launch one arm on the campaign's workflow line")
    run.add_argument("--campaign", type=Path, required=True)
    run.add_argument("--arm", choices=EXPORTED, default="B")
    run.add_argument("--check-only", action="store_true")
    run.add_argument("--defer-review", action="store_true")
    run.add_argument("--resume", type=Path, help="an arm folder whose run waits at review")
    args = parser.parse_args()
    if args.action == "provision":
        provision(args)
        return
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    folder = args.resume or args.campaign / (stamp + "-" + args.arm)
    folder.mkdir(parents=True, exist_ok=bool(args.resume))
    print(folder, flush=True)
    try:
        exercise(args, folder)
    except Exception as error:
        save(folder / "failure.json", {"error": repr(error)})
        raise


if __name__ == "__main__":
    main()
