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
import base64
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
import time
from datetime import UTC, datetime
from http.server import ThreadingHTTPServer
from pathlib import Path
from uuid import UUID, uuid4

import yaml
from tests.conformance.fixtures.graph_research_gateway import ResearchGateway
from tests.conformance.fixtures.loop_chat_gateway import judged_submit
from tests.conformance.fixtures.sdk_chat_gateway import content_text
from tools.dev.planes import read_env_file
from tools.fixtures.graph.graph_covered_fixture import wait_for
from tools.fixtures.graph.graph_research_fixture import items as research_items
from tools.fixtures.graph.graph_session import checked_reply, save
from tools.fixtures.graph.graph_session_two import check
from tools.fixtures.graph.provision_catalog_fixture import ROOT, Fixture, require
from tools.fixtures.graph.reopen_graph_handoff import reopen
from tools.fixtures.graph.rs1_application import read_calls, read_products
from tools.fixtures.graph.rs1_people import ENROLLED, GENERATED, SignedPage
from tools.fixtures.graph.rs1_people import OWNER as OPERATIONS
from tools.record.paid_transcript import pages

from mission_control.adapters.postgres.scope import AsyncpgLoginPool
from mission_control.adapters.postgres.wrappers.functions import (
    update_person_catalog,
    update_person_operations,
)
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


def variant(source, money=None):
    """The installed manifest; with `money`, also a run money budget, which a fork needs."""
    body = (
        source.replace(b"provider:deep_agents@1", b"provider:deep_agents@0.7.43")
        .replace(b"model:scripted@1", b"model:rs1-reviewed-writer@1")
        .replace(b"model:scripted-judge@1", b"model:rs1-reviewed-judge@1")
        .replace(b"ai-engineer:evidence_report@1", CARD.encode())
    )
    if money is None:
        return body
    line = re.compile(rb"(?m)^    model: model:rs1-reviewed-writer@1(\r?\n)")
    (found,) = line.finditer(body)
    end = found.group(1)
    budget = end.join(
        [
            b"    budget:",
            b"      scope: run",
            b"      money:",
            b"        currency: USD",
            b"        maximum: '" + money.encode() + b"'",
        ]
    )
    return body[: found.end()] + budget + end + body[found.end() :]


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


async def change_operations(person, before, after):
    pool = AsyncpgLoginPool("mc_admin", find_admin_url(ROOT), role="mc_installation")
    try:
        result = await update_person_operations(pool, tenant(), person, before, after)
    finally:
        await pool.close()
    require(result in ("updated", "unchanged"), "Operation compare-and-swap: " + str(result))
    return result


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
                row = fixture.call("publisher", "catalog_put", {"document": document})
            except RuntimeError as error:
                if "ITEM_VERSION_EXISTS" not in str(error):
                    raise
                row = fixture.call("owner", "catalog_show", {"ref": ref})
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


def store_gateway_key(folder):
    """The scripted supplier's key: the gateway model items name `secret:gateway_key` (10,
    R-10-83), sent to the loopback supplier. The owner stores it with `missionctl access secret
    put`, the value on standard input; a fixture value, not a credential."""
    profile = GENERATED / "profile"
    done = subprocess.run(
        [
            str(ROOT / ".venv/Scripts/missionctl.exe"),
            *("access", "secret", "put", "--name", "gateway_key", "--hosts", "localhost", "--json"),
        ],
        cwd=ROOT,
        input="rs1-fixture-gateway-0001\n",
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=120,
        env=dict(os.environ, HOME=str(profile), USERPROFILE=str(profile)),
    )
    require(done.returncode == 0, f"access_secret_put gateway_key refused: {done.stdout[-400:]}")
    save(folder / "gateway-key.json", json.loads(done.stdout).get("reply"))


def provision(args):
    folder = args.campaign / "provision"
    folder.mkdir(parents=True, exist_ok=True)
    body = variant(original())
    for name in ("worker-binding.json", "admission-binding.json"):
        require((args.ks_runtime / name).exists(), f"KS runtime lacks {name}; serve KS first")
    bodies = catalog(args.supplier_port)
    fixture = Fixture(OWNER, None, {}, "rs1-" + uuid4().hex[:8] + "-")
    fixture.mint("publisher", "publisher", "publisher", [], [r.split("@")[0] for r in bodies])
    store_gateway_key(folder)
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
        result = asyncio.run(change_grants(person.person, wanted))
    else:
        person = SignedPage("Ada", operations=OPERATIONS, families=wanted)
        save(GRANTS, {"person": str(person.person), "families": sorted(wanted)})
        result = "enrolled"
    held = json.loads(GRANTS.read_bytes())
    held["families"] = sorted(set(held["families"]) | wanted)
    try:
        before = held.get("operations") or sorted(set(ENROLLED))
        operations = asyncio.run(change_operations(person.person, before, OPERATIONS))
        held["operations"] = OPERATIONS
        save(GRANTS, held)
        if args.budget_policy:
            version = held.get("budget_policy_version", 0)
            policy = person.call(
                "control_budget",
                {
                    "expected_version": version,
                    "maximum_usd": args.budget_policy,
                    "price_ref": "price:fixture@1",
                    "usd_per_token": "0.000001",
                },
            )
            save(folder / "budget-policy.json", policy)
            require(receipt_of(policy).get("state") == "configured", "Budget policy refused")
            held["budget_policy_version"] = receipt_of(policy)["version"]
            save(GRANTS, held)
    finally:
        person.http.close()
    save(
        folder / "person.json",
        {
            "person": str(person.person),
            "grant": result,
            "families": sorted(wanted),
            "operations": {"before": before, "after": OPERATIONS, "result": operations},
            "budget_policy": held.get("budget_policy_version"),
        },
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
        "/v1/acts/workflow_compose",
        headers={"MC-Request-Id": request_id},
        files={
            "manifest": ("manifest.yaml", body),
            "request": (None, json.dumps(fields), "application/json"),
        },
    )
    reply = checked_reply(response.json())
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


def start(campaign, person, folder, checked, body, begin=True):
    workflow = checked["workflow_id"]
    params = {
        "workflow_id": workflow,
        "lock_hash": checked["lock"]["hash"],
        "inputs": {"topic": "OpenAI SDK release evidence"},
    }
    receipt = person.call("launch_submit", params, body)
    save(folder / "submit.json", receipt)
    run = receipt["run_id"]
    plan = person.call("launch_plan", {"run_id": run})
    display = person.call("launch_approval", {"approval_id": receipt["approval_id"]})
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
        person.call(
            "launch_approve", hashes | {"approval_id": receipt["approval_id"], "answer": "yes"}
        ),
    )
    if not begin:
        return {"run_id": run, "configuration_hash": plan["configuration_hash"]}
    save(folder / "start.json", person.call("launch_start", {"run_id": run}))
    settings = campaign_settings(campaign)
    if "workflow_id" not in settings:
        save(campaign / "campaign.json", settings | {"workflow_id": workflow})
    return run


def product_rows(campaign, run):
    return [row for row in read_products(campaign / "product.sqlite") if row[2]["run_id"] == run]


def finish_review(args, folder, person, run):
    report, data = reopen(person, run, "reports", "report")
    require(data == EXPORTED[args.arm], "Report differs from chapter bytes")
    packet = person.read("run_round", {"run_id": run, "address": "review", "round": 1})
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
    act, shown = person.stage("control_review_resolve", fields)
    save(folder / "review-display.json", shown)
    result = person.confirm(act)
    save(folder / "decision.json", result.json())
    require(result.json()["reply"]["receipt"]["state"] == "effective", "Review refusal")
    wait_for(lambda: person.read("run_show", {"run_id": run})["accepted"], "Run not accepted", 120)
    fresh = SignedPage("Ada")
    try:
        revision, opened = reopen(fresh, run, "reports", "report")
        save(
            folder / "independent.json",
            {"revision": revision, "text": opened, "run": fresh.read("run_show", {"run_id": run})},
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


class Divergent(RuntimeError):
    """The first receipt that differs from the expected product; the arm stops there."""


def receipt_of(reply):
    return (reply or {}).get("receipt", reply) or {}


def units_of(person, run):
    return {u["address"]: u for u in pages(person.read, run, "run_units", "units")}


def show(person, run):
    return person.read("run_show", {"run_id": run})


def ended(person, run, what, seconds=150):
    return wait_for(lambda: (r := show(person, run))["status"] == "ended" and r, what, seconds)


def report_revision(person, run, revision):
    fields = {"run_id": run, "address": "reports", "attempt": 1, "output": "report"}
    return person.read("run_output", fields | {"revision": revision})


def signed_review(person, run, round_, packet, action, payload, folder, name):
    fields = {
        "kind": "checkpoint",
        "task": run + "/review",
        "round": round_,
        "packet_hash": packet["packet_hash"],
        "decision_id": uuid4().hex,
        "purpose": "checkpoint",
        "action": action,
        "payload": payload,
        "result_hash": hash_canonical({"action": action, "payload": payload}),
    }
    act, shown = person.stage("control_review_resolve", fields)
    save(folder / (name + "-display.json"), shown)
    result = person.confirm(act).json()
    save(folder / (name + ".json"), result)
    return receipt_of(result.get("reply"))


def diverge(folder, state, step, person, reply, args):
    run = state["parent"]
    status = show(person, run)
    receipt = {
        "step": step,
        "run_id": run,
        "address": "review",
        "round": state.get("round"),
        "run_position": status["position"],
        "run_status": status["status"],
        "review_unit": units_of(person, run).get("review"),
        "reply": reply,
        "repeat": (
            "python tools/fixtures/graph/rs1_delivery.py run --campaign "
            f"{args.campaign} --arm fork --resume {folder}"
        ),
    }
    save(folder / "divergence.json", receipt)
    raise Divergent(f"{step}: {json.dumps(reply)[:600]}")


def destination(person, folder, source, money, workflow):
    """Check, submit and approve a pending run of the line, never started: a fork destination."""
    body = variant(source, money)
    checked = lock_variant(person, folder, source, body, workflow)
    return start(None, person, folder, checked, body, begin=False)


def fork_arm(args, folder, person, run, child):
    """Pause the review, sign C (held: point P), fork the child at P, edit the parent to U in the
    next round, then choose the child: C reaches both destinations from the child, U nowhere.

    Expected products: the ledger's rs1-fork-runs/expected.json, written before this arm ran.
    """
    money = campaign_settings(args.campaign)["child_money"]
    state = {"parent": run, "child": child["run_id"], "child_config": child["configuration_hash"]}

    def remember(**fields):
        state.update(fields)
        save(folder / "fork.json", state)

    remember(stage="started", rows_before=len(read_products(args.campaign / "product.sqlite")))

    def review_open():
        return units_of(person, run)["review"]["wait_detail"] == "checkpoint_review"

    wait_for(review_open, "Review round 1 not open", 120)
    target = {"run_id": run, "address": "review", "attempt": 0, "generation": 1}
    pause = receipt_of(
        person.call("control_command", {"kind": "pause", "target": target, "payload": {}})
    )
    save(folder / "pause.json", pause)
    require(pause.get("state") == "applied", "Checkpoint pause refused")
    report, data = reopen(person, run, "reports", "report")
    require(data == C, "Parent report differs from C")
    packet = person.read("run_round", {"run_id": run, "address": "review", "round": 1})
    save(folder / "packet.json", packet)
    revisions = [r["revision_id"] for r in packet["packet"]["entries"]]
    require(report["revision_id"] in revisions and len(revisions) == 2, "Signed subjects differ")
    require(not product_rows(args.campaign, run), "Product dispatched before review")
    receipt = signed_review(
        person, run, 1, packet, "accept", {"revisions": revisions}, folder, "decision"
    )
    require(receipt.get("state") == "effective" and receipt.get("held") is True, "Review not held")
    point = receipt["position"]
    remember(
        stage="held",
        point=point,
        review_act=receipt["act"],
        c_revision=report["revision_id"],
        c_hash=report["hash"],
        pause_ref=pause["pause_ref"],
        target=target,
    )
    time.sleep(3)  # any tick that could close the run has had its turn
    held = {"run": show(person, run), "review": units_of(person, run)["review"]}
    save(folder / "held.json", held)
    require(
        held["run"]["status"] == "active"
        and held["review"]["status"] == "ready"
        and held["review"]["wait_reason"] == "paused"
        and not held["run"].get("publications")
        and not product_rows(args.campaign, run),
        "Parent moved past its held review",
    )
    source = {
        "run_id": run,
        "address": "review",
        "attempt": 0,
        "generation": 1,
        "entry": "review/review:1",
        "position": point,
    }
    variants = [{"name": "child", "allocation": {"USD": money}}]
    preview = receipt_of(
        person.call("control_fork_prepare", {"source": source, "variants": variants})
    )
    save(folder / "fork-preview.json", preview)
    require(
        preview.get("state") == "prepared"
        and preview["plan"]["restore_level"] == "reviewed snapshot",
        "Unexpected review fork plan",
    )
    destinations = [
        {
            "name": "child",
            "run_id": state["child"],
            "configuration_hash": state["child_config"],
            "diff_hash": preview["plan"]["variants"][0]["diff_hash"],
        }
    ]
    fields = {"plan_ref": preview["plan_ref"], "plan_hash": preview["hash"]}
    altered = preview["hash"][:-1] + ("0" if preview["hash"][-1] != "0" else "1")
    stale = person.act(
        "control_fork_start", fields | {"plan_hash": altered, "destinations": destinations}
    )
    stale_child = show(person, state["child"])
    save(folder / "negative-stale-display.json", {"reply": stale, "child": stale_child})
    require(
        receipt_of(stale).get("state") != "started" and stale_child.get("started_at") is None,
        "A stale display started the fork",
    )
    started = receipt_of(person.act("control_fork_start", fields | {"destinations": destinations}))
    save(folder / "fork-at-point.json", started)
    require(started.get("state") == "started", "Fork did not start")
    unchosen = ended(person, state["child"], "Child did not close")
    save(
        folder / "child-unchosen.json", {"run": unchosen, "units": units_of(person, state["child"])}
    )
    require(
        unchosen["accepted"]
        and not unchosen.get("publications")
        and not product_rows(args.campaign, state["child"]),
        "The unchosen child published",
    )
    inherited = report_revision(person, state["child"], 1)
    save(folder / "child-report-revision.json", inherited)
    require(
        inherited["revision"]["revision_id"] == state["c_revision"]
        and inherited["revision"].get("inherited") == {"run_id": run, "position": point},
        "The child does not inherit the parent's C at P",
    )
    remember(stage="forked", group=preview["plan_ref"], plan_hash=preview["hash"])
    resumed = receipt_of(
        person.call(
            "control_command",
            {"kind": "resume", "target": target, "payload": {"pause_ref": pause["pause_ref"]}},
        )
    )
    save(folder / "resume.json", resumed)
    require(resumed.get("state") == "applied", "Resume refused")
    parent_edit(args, folder, person, state, remember)


def parent_edit(args, folder, person, state, remember):
    """Round 2 of the parent's review: the reviewed edit to U, then the choice of the child."""
    run, child = state["parent"], state["child"]
    remember(round=2)

    def round_open():
        return units_of(person, run)["review"]["wait_detail"] == "checkpoint_review"

    wait_for(round_open, "Round 2 not open", 120)
    packet = person.read("run_round", {"run_id": run, "address": "review", "round": 2})
    save(folder / "packet-2.json", packet)
    data = base64.b64encode(U.encode()).decode()
    fields = {
        "run_id": run,
        "address": "review",
        "round": 2,
        "parent": state["c_revision"],
        "data_base64": data,
    }
    edit = person.post("control_review_edit", fields)
    save(folder / "edit-candidate.json", edit)
    edited = receipt_of(edit.get("reply"))
    if not edited.get("edited_ref"):
        diverge(folder, state, "control_review_edit", person, edit, args)
    payload = {
        "parent": state["c_revision"],
        "expected_head": state["c_revision"],
        "edited_ref": edited["edited_ref"],
        "digest": edited["digest"],
    }
    receipt = signed_review(person, run, 2, packet, "edit_it_yourself", payload, folder, "review-2")
    if receipt.get("state") != "effective":
        diverge(folder, state, "control_review_resolve edit_it_yourself", person, receipt, args)
    u_revision = receipt["edited"]["revision_id"]
    remember(stage="edited", u_revision=u_revision)
    parent_end = ended(person, run, "Parent did not close")
    parent_u = report_revision(person, run, 2)
    child_c = report_revision(person, child, 1)
    save(folder / "parent-ended.json", {"run": parent_end, "u": parent_u, "child": child_c})
    require(
        parent_u["revision"]["revision_id"] == u_revision
        and parent_u["revision"]["hash"] == "sha256:" + hashlib.sha256(U.encode()).hexdigest()
        and child_c["revision"]["revision_id"] == state["c_revision"]
        and not parent_end.get("publications"),
        "Parent lost U, published, or the child lost C",
    )
    time.sleep(3)
    require(not read_products(args.campaign / "product.sqlite")[state["rows_before"] :], "Early")
    choose(args, folder, person, state, remember)


def choose(args, folder, person, state, remember):
    child = state["child"]
    fields = {"group": state["group"], "destination": child, "expected_generation": 1}
    request = uuid4().hex
    choice = person.act("control_fork_choose", fields, request)
    save(folder / "choose.json", choice)
    require(receipt_of(choice).get("state") == "selected", "Choice refused")
    remember(stage="chosen", choice_request=request)

    def delivered():
        run = show(person, child)
        rows = run.get("publications") or []
        return len(rows) == 2 and all(p.get("state") == "delivered" for p in rows) and run

    final = wait_for(delivered, "The child's C was not delivered to both targets", 180)
    save(folder / "child-delivered.json", final)
    duplicate = person.act("control_fork_choose", fields, request)
    stale = person.act("control_fork_choose", fields)
    save(folder / "negative-duplicate-choice.json", duplicate)
    save(folder / "negative-stale-generation.json", stale)
    require(receipt_of(duplicate) == receipt_of(choice), "A repeated choice did not replay")
    refusals = stale.get("refusals") or [{}]
    require(
        refusals[0].get("code") == "TARGET_CHANGED",
        "A stale generation was not refused TARGET_CHANGED",
    )
    time.sleep(3)
    ((key, receipt, request_doc, raw),) = product_rows(args.campaign, child)
    calls = read_calls(args.campaign / "product.sqlite", key)
    require(
        raw.decode() == C
        and receipt["revision_id"] == state["c_revision"]
        and [m for m, _ in calls].count("POST") == 1,
        "The application holds something other than the child's single C",
    )
    request_doc = {k: v for k, v in request_doc.items() if k != "body_base64"}
    save(
        folder / "application-read.json",
        {"receipt": receipt, "calls": calls, "body": raw.decode(), "request": request_doc},
    )
    forbidden = {"sha256:" + hashlib.sha256(x.encode()).hexdigest() for x in (A, U)}
    stored = read_products(args.campaign / "product.sqlite")
    require(not product_rows(args.campaign, state["parent"]), "The parent published")
    require(
        all(row[1]["hash"] not in forbidden for row in stored), "U or A reached the application"
    )
    fresh = SignedPage("Ada")
    try:
        revision = report_revision(fresh, child, 1)["revision"]
        save(
            folder / "independent.json",
            {"revision": revision, "text": C, "run": show(fresh, child)},
        )
    finally:
        fresh.http.close()
    remember(stage="delivered")


def closed_source(args, folder, person, source):
    """A fork at the review of a line that already published is refused (`source_published`)."""
    arm = Path(args.closed_source)
    run = json.loads((arm / "submit.json").read_bytes())["run_id"]
    review = json.loads((arm / "decision.json").read_bytes())["reply"]["receipt"]
    workflow = json.loads((arm.parent / "campaign.json").read_bytes())["workflow_id"]
    money = campaign_settings(args.campaign)["child_money"]
    out = folder / "negative-closed-source"
    child = destination(person, out, source, money, workflow)
    point = {
        "run_id": run,
        "address": "review",
        "attempt": 0,
        "generation": 1,
        "entry": "review/review:1",
        "position": review["position"],
    }
    variants = [{"name": "child", "allocation": {"USD": money}}]
    preview = receipt_of(
        person.call("control_fork_prepare", {"source": point, "variants": variants})
    )
    save(out / "fork-preview.json", preview)
    reply = None
    if preview.get("state") == "prepared":
        destinations = [
            {
                "name": "child",
                "run_id": child["run_id"],
                "configuration_hash": child["configuration_hash"],
                "diff_hash": preview["plan"]["variants"][0]["diff_hash"],
            }
        ]
        reply = person.act(
            "control_fork_start",
            {
                "plan_ref": preview["plan_ref"],
                "plan_hash": preview["hash"],
                "destinations": destinations,
            },
        )
    after = {"source": show(person, run), "destination": show(person, child["run_id"])}
    save(out / "fork-at-point.json", {"reply": reply, "after": after})
    refused = receipt_of(reply) if reply else preview
    require(
        refused.get("state") != "started" and after["destination"].get("started_at") is None,
        "A fork after terminal close started",
    )
    return refused


def line_settings(args):
    """A line's money budgets are fixed by its first launch; a fork line needs them on every run."""
    settings = campaign_settings(args.campaign)
    given = {"money": args.money, "child_money": args.child_money}
    for key, value in given.items():
        if value is None:
            continue
        if key in settings:
            require(settings[key] == value, f"This line already runs with {key} {settings[key]}")
        elif "workflow_id" in settings:
            raise RuntimeError(f"{key} is fixed by the line's first launch")
        settings[key] = value
    save(args.campaign / "campaign.json", settings)
    return settings


def exercise(args, folder):
    source = original()
    settings = line_settings(args)
    body = variant(source, settings.get("money"))
    person = SignedPage("Ada")
    try:
        if args.resume:
            resume(args, folder, person)
            return
        workflow = settings.get("workflow_id")
        checked = lock_variant(person, folder, source, body, workflow)
        if args.check_only:
            return
        require(args.arm == "B" or workflow, "Previous workflow ID missing")
        child = None
        if args.arm == "fork":
            require(settings.get("child_money"), "A fork line needs --money and --child-money")
            child = destination(person, folder / "child", source, settings["child_money"], workflow)
        with ModelServer(("127.0.0.1", settings["supplier_port"]), ScriptedModels) as server:
            server.folder, server.arm, server.barrier = folder, args.arm, threading.Event()
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                run = start(args.campaign, person, folder, checked, body)
                print(run, flush=True)

                def ready():
                    units = list(pages(person.read, run, "run_units", "units"))
                    if any("item:b" in u["address"] and u["status"] == "accepted" for u in units):
                        server.barrier.set()
                    if any(u["held"] or u["wait_detail"] == "checkpoint_review" for u in units):
                        return units
                    return None

                save(folder / "pre-review-units.json", wait_for(ready, "Did not reach review", 180))
                if args.arm == "fork":
                    fork_arm(args, folder, person, run, child)
                    if args.closed_source:
                        closed_source(args, folder, person, source)
                elif not args.defer_review:
                    finish_review(args, folder, person, run)
            finally:
                server.barrier.set()
                server.shutdown()
    finally:
        person.http.close()


def resume(args, folder, person):
    """Continue an arm from its folder: a deferred review, or a fork arm after its fork."""
    if args.arm != "fork":
        finish_review(
            args, folder, person, json.loads((folder / "submit.json").read_bytes())["run_id"]
        )
        return
    state = json.loads((folder / "fork.json").read_bytes())

    def remember(**fields):
        state.update(fields)
        save(folder / "fork.json", state)

    require(state["stage"] in ("forked", "edited"), "Resume a fork arm after its fork or edit")
    if state["stage"] == "edited":
        choose(args, folder, person, state, remember)
    else:
        parent_edit(args, folder, person, state, remember)
    if args.closed_source:
        closed_source(args, folder, person, original())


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
    seed.add_argument("--budget-policy", help="the person's run budget policy maximum, USD")
    run = sub.add_parser("run", help="launch one arm on the campaign's workflow line")
    run.add_argument("--campaign", type=Path, required=True)
    run.add_argument("--arm", choices=EXPORTED, default="B")
    run.add_argument("--check-only", action="store_true")
    run.add_argument("--defer-review", action="store_true")
    run.add_argument("--resume", type=Path, help="an arm folder to continue (review or fork)")
    run.add_argument("--money", help="the line's run money budget, USD (fixed at its first run)")
    run.add_argument("--child-money", help="a fork destination's money budget and allocation")
    run.add_argument(
        "--closed-source", help="fork arm: an ended, published arm folder for the refused fork"
    )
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
