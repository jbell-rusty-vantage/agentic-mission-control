"""Provision and drive graph-session fixtures against an independent local MC installation."""

import argparse
import hashlib
import json
import os
import re
import time
from pathlib import Path
from uuid import uuid4

import yaml
from tools.dev.runs import Client, check_evidence, evidence, pages, record
from tools.fixtures.graph.provision_catalog_fixture import OPS, ROOT, Fixture, require

from mission_control.adapters.local.missionctl_profile import read_profile_file


def checked_reply(envelope):
    """What a manifest's check replied, from a `workflow_compose` envelope: the reply's `check`;
    when validate refused and `check` is null, the compose outcome with validate's refusals; an
    envelope that holds no compose reply (a refusal) as it is."""
    composed = envelope.get("reply") or envelope
    if "validate" not in composed:
        return composed
    if composed.get("check") is not None:
        return composed["check"]
    return {"outcome": composed["outcome"], "refusals": composed["validate"].get("refusals", [])}


def save(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def documents(specs):
    register = (specs / "fixtures.md").read_text(encoding="utf-8").split("## Checkpoint 2.1")[0]
    names = re.findall(r"^\| `([^`]+)` \|", register, re.MULTILINE)
    stream = re.split(rb"(?m)^---[ \t]*\r?\n", (specs / "atlas.yml").read_bytes())[1:]
    data = {s.split(b" |", 1)[0][2:].decode(): s for s in stream}
    require(len(names) == 31, "Expected 31 Session 1 atlas headings")
    handoff = (specs / "transfer-agent.yml").read_bytes()
    enabled = yaml.safe_load(handoff)
    stages = enabled["workflow"]["stages"]
    stages[0]["environment"] = {"capabilities": ["mcp_server:graph-lookup@1"]}
    stages[2]["environment"] = {"model": "model:graph-session@2"}
    on = yaml.safe_dump(enabled, sort_keys=False).encode()
    stages[:] = [s for s in stages if s["key"] != "prepare_reader"]
    reader = stages[-1]
    reader["inputs"] = [b for b in reader["inputs"] if b["name"] != "notes"]
    cases = {name: data[name] for name in names} | {
        "transfer-agent": handoff,
        "handoff-on": on,
        "handoff-off": yaml.safe_dump(enabled, sort_keys=False).encode(),
    }
    workspace = yaml.safe_load(cases["workspace-continuation"])
    workspace["workflow"]["stages"][1].pop("inputs")
    cases["workspace-empty"] = yaml.safe_dump(workspace, sort_keys=False).encode()
    race = yaml.safe_load(on)
    race["workflow"]["environment"]["model"] = "model:graph-race@1"
    race["workflow"]["stages"][2]["environment"]["model"] = "model:graph-race@1"
    race["workflow"]["stages"][0]["outputs"].append(
        {"name": "ready", "form": "text", "media_type": "text/plain"}
    )
    cases["handoff-head-race"] = yaml.safe_dump(race, sort_keys=False).encode()
    judge = yaml.safe_load(on)
    judge["workflow"]["stages"][-1]["role"] = "judge"
    cases["handoff-judge"] = yaml.safe_dump(judge, sort_keys=False).encode()

    def checks(level):
        return [{"use": "check:unique_keys@1", "params": {"field": "key"}, "severity": level}]

    outputs = [
        {"name": "rows", "form": "collection", "schema": "schema:sdk@1"},
        {
            "name": "warning",
            "form": "collection",
            "schema": "schema:sdk@1",
            "checks": checks("warn"),
        },
        {
            "name": "blocking",
            "form": "collection",
            "schema": "schema:sdk@1",
            "checks": checks("block"),
        },
        {"name": "small", "form": "text", "media_type": "text/plain", "max_bytes": 4},
    ]
    cases["output-checks"] = yaml.safe_dump(
        {
            "manifest_version": 1,
            "workflow": {
                "key": "output-checks",
                "environment": {
                    "model": "model:graph-checks@1",
                    "provider": "provider:deep_agents@0.7.43",
                },
                "transfer": {"profile": "transfer_profile:standard@1"},
                "stages": [
                    {
                        "kind": "agent",
                        "key": "write",
                        "instruction": "Exercise the four declared output contracts.",
                        "outputs": outputs,
                    }
                ],
            },
        },
        sort_keys=False,
    ).encode()
    intents = yaml.safe_load(cases["output-checks"])
    intents["workflow"]["key"] = "submit-intents"
    intents["workflow"]["environment"]["model"] = "model:graph-intents@1"
    intents["workflow"]["stages"][0]["outputs"] = [
        {"name": name, "form": "text", "media_type": "text/plain"} for name in ("alpha", "beta")
    ]
    cases["submit-intents"] = yaml.safe_dump(intents, sort_keys=False).encode()
    for arm in (
        "paged",
        "budget",
        "empty",
        "redacted",
        "citation",
        "oversize",
        "optional",
        "permission",
    ):
        variant = yaml.safe_load(on)
        workflow = variant["workflow"]
        producer, _, writer, reader = workflow["stages"]
        model_ref = f"model:graph-{arm}@1"
        workflow["environment"]["model"] = model_ref
        writer["environment"]["model"] = model_ref
        if arm == "budget":
            writer["handoff_for"]["transcript"]["max_bytes"] = 15
        if arm == "permission":
            writer["handoff_for"]["transcript"]["sources"] = ["audit"]
        if arm == "empty":
            producer["instruction"] = (
                "Submit the evidence file. The fixture has no lookup response."
            )
        if arm == "redacted":
            producer["environment"]["capabilities"] = ["mcp_server:graph-redacted@1"]
        if arm == "optional":
            writer["on_reject"] = {"route": "unavailable"}
            workflow["stages"].append(
                {
                    "key": "unavailable",
                    "kind": "agent",
                    "instruction": "Record that the handoff was unavailable.",
                    "outputs": [{"name": "notice", "form": "text", "media_type": "text/plain"}],
                }
            )
            reader["inputs"][1]["required"] = False
            reader["inputs"].append(
                {
                    "name": "gap",
                    "from": "unavailable.notice",
                    "required": False,
                    "placement": "inline",
                }
            )
            reader["join"] = "all_settled"
        cases[f"handoff-{arm}"] = yaml.safe_dump(variant, sort_keys=False).encode()
    return cases


def catalog(specs):
    fixture = ROOT / "tests/acceptance/data/08_agent_configuration"
    model = yaml.safe_load(
        (fixture / "sdk_gateway/items/model/release-gateway@1.yaml").read_bytes()
    )["body"]
    model.update(model="graph-session-1", base_url="http://127.0.0.1:18896/v1")
    fields = {
        "accepted": {"type": "boolean"},
        "score": {"type": "integer"},
        "progress": {"type": "boolean"},
    }
    result = {
        "type": "object",
        "additionalProperties": False,
        "required": list(fields),
        "properties": fields,
    }
    return {
        "model:scripted@1": model,
        "model:graph-session@2": {**model, "base_url": "http://127.0.0.1:18906/v1"},
        "model:graph-workspace@1": {**model, "base_url": "http://127.0.0.1:18909/v1"},
        "model:graph-race@1": {
            **model,
            "model": "graph-race",
            "base_url": "http://127.0.0.1:18913/v1",
        },
        "model:graph-intents@1": {
            **model,
            "model": "graph-intents",
            "base_url": "http://127.0.0.1:18912/v1",
        },
        "model:graph-checks@1": {
            **model,
            "model": "graph-checks",
            "base_url": "http://127.0.0.1:18911/v1",
        },
        "model:graph-standards@1": {
            **model,
            "model": "graph-standards",
            "base_url": "http://127.0.0.1:18910/v1",
        },
        **{
            f"model:graph-{arm}@1": {
                **model,
                "model": f"graph-{arm}",
                "base_url": "http://127.0.0.1:18907/v1",
            }
            for arm in (
                "paged",
                "budget",
                "empty",
                "redacted",
                "citation",
                "oversize",
                "optional",
                "permission",
            )
        },
        "schema:check_result@1": {"document": result},
        "schema:cited-handoff@1": {
            "document": json.loads((specs / "cited-handoff.schema.json").read_bytes())
        },
        "schema:sdk@1": {
            "document": {
                "type": "object",
                "additionalProperties": False,
                "required": ["key"],
                "properties": {"key": {"type": "string", "minLength": 1}},
            }
        },
        "mcp_server:graph-lookup@1": {"transport": "http", "url": "http://127.0.0.1:18897/mcp"},
        "mcp_server:graph-redacted@1": {"transport": "http", "url": "http://127.0.0.1:18908/mcp"},
        "agent_profile:evidence-handoff@1": {"settings": {"model": "model:scripted@1"}},
    }


def provision(args):
    f = Fixture(args.owner, None, {}, "s1-archive-")
    items = catalog(args.packet)
    families = [ref.rsplit("@", 1)[0] for ref in items]
    profiles = {}
    profiles["publisher"] = f.mint("publisher", "publisher", "graph-publisher", [], families)
    for label in ("first", "repeat"):
        rows = {}
        for ref, body in items.items():
            rows[ref] = f.call(
                "publisher", "catalog_put", {"document": yaml.safe_dump({"ref": ref, "body": body})}
            )
            save(args.out / f"seed-{label}.json", rows)
        if label == "first":
            first = rows
        else:
            require(
                all(
                    first[k]["hash"] == v["hash"] and first[k]["ref"] == v["ref"]
                    for k, v in rows.items()
                ),
                "Repeated seed moved",
            )
    families.extend(["provider:deep_agents", "transfer_profile:standard", "schema:text"])
    families.append("check:unique_keys")
    profiles["author"] = f.mint("author", "agent", "graph-author", OPS, families)
    save(args.out / "profiles.json", profiles)


def check(args, author, name, source):
    folder = args.out / name
    folder.mkdir(parents=True, exist_ok=True)
    installed = source.replace(b"provider:deep_agents@1", b"provider:deep_agents@0.7.43")
    if name.startswith("workspace-"):
        installed = installed.replace(b"model:scripted@1", b"model:graph-workspace@1")
    if name == "notes-trace-answers":
        installed = installed.replace(b"model:scripted@1", b"model:graph-standards@1")
    if name.startswith("handoff-") or (args.holds and args.holds.name != "graph-holds-1"):
        installed = installed.replace(b"model:scripted@1", b"model:graph-session@2")
    for variant, body in (("source", source), ("installed", installed)):
        rid = uuid4().hex
        response = author.http.post(
            "/v1/acts/workflow_compose",
            headers={"MC-Request-Id": rid},
            files={
                "manifest": ("manifest.yaml", body),
                "request": (None, "{}", "application/json"),
            },
        )
        env = response.json()
        checked = checked_reply(env)
        (folder / f"{variant}.yaml").write_bytes(body)
        save(
            folder / f"{variant}-check.json",
            {
                "request_id": rid,
                "source_sha256": hashlib.sha256(body).hexdigest(),
                "http_status": response.status_code,
                "reply": checked,
            },
        )
    return checked, body


def launch(args, author, name, checked, body):
    require(checked.get("outcome") == "passed", str(checked.get("refusals")))
    inputs = getattr(
        args, "inputs", {"topic": "SDK release"} if name.startswith("handoff-") else {}
    )
    fields = {
        "workflow_id": checked["workflow_id"],
        "lock_hash": checked["lock"]["hash"],
        "inputs": inputs,
    }
    seal = author.call("launch_submit", fields, body)
    run = seal["run_id"]
    dest = args.out / name / run
    save(dest / "submit.json", seal)
    owner = Client(read_profile_file(args.owner))
    try:
        plan = owner.call("launch_plan", {"run_id": run})
        approval = owner.call("launch_approval", {"approval_id": seal["approval_id"]})
        keys = ("configuration_hash", "plan_hash", "renderer_version")
        require(
            approval["state"] == "pending" and all(approval[k] == plan[k] for k in keys),
            "Approval moved",
        )
        require(
            plan["configuration_hash"] == seal["configuration_hash"]
            and plan["plan_hash"] == seal["plan_hash"],
            "Submission moved",
        )
        save(dest / "plan.json", plan)
        save(
            dest / "approve.json",
            owner.call(
                "launch_approve",
                {k: plan[k] for k in keys} | {"approval_id": seal["approval_id"], "answer": "yes"},
            ),
        )
        if name == "notes-trace-answers" and args.holds:
            for suffix in ("reached", "release"):
                (args.holds / ("person." + suffix)).unlink(missing_ok=True)
        if name == "handoff-head-race" and args.holds:
            for suffix in ("reached", "release"):
                (args.holds / ("edit." + suffix)).unlink(missing_ok=True)
        save(dest / "start.json", owner.call("launch_start", {"run_id": run}))
        print(run, flush=True)
        deadline = time.monotonic() + 110
        while time.monotonic() < deadline:
            units = list(pages(owner.read, run, "run_units", "units"))
            states = {u["address"]: u["status"] for u in units}
            if args.holds:
                if (
                    name == "handoff-head-race"
                    and (args.holds / "edit.reached").exists()
                    and not (args.holds / "edit.release").exists()
                ):
                    import base64

                    from tools.fixtures.graph.prove_output_head_move import invite

                    from mission_control.domain.engine.canonical_json import hash_bytes

                    request = {
                        "run_id": run,
                        "address": "investigate",
                        "attempt": 1,
                        "output": "report",
                        "revision": 2,
                    }
                    selected = owner.read("run_output", request)["revision"]
                    replacement = ("Edited evidence " + uuid4().hex).encode()
                    ticket, signed = invite(
                        owner,
                        run,
                        selected["revision_id"],
                        hash_bytes(replacement),
                        "prepare_reader",
                    )
                    changed = owner.call(
                        "control_edit_output",
                        {
                            "request_ref": ticket,
                            "displayed_revision": selected["revision_id"],
                            "data_base64": base64.b64encode(replacement).decode(),
                        },
                    )["receipt"]
                    require(changed["state"] == "edited", str(changed))
                    next_revision = owner.read("run_output", request | {"revision": 3})["revision"]
                    save(
                        dest / "r2-r3-edit.json",
                        {
                            "request_ref": ticket,
                            "r2": selected,
                            "answer": signed,
                            "edit": changed,
                            "r3": next_revision,
                        },
                    )
                    (args.holds / "edit.release").touch()
                if (
                    name == "notes-trace-answers"
                    and (args.holds / "person.reached").exists()
                    and not (args.holds / "person.release").exists()
                ):
                    from standard_answer_fixture import answer

                    save(dest / "authenticated-answer.json", answer(owner, run))
                    (args.holds / "person.release").touch()
                for hold in ("repair", "audit"):
                    gate = args.holds / (hold + ".release")
                    if (
                        (args.holds / (hold + ".reached")).is_file()
                        and not gate.exists()
                        and (
                            hold == "repair"
                            or states.get("investigate") == "succeeded"
                            or states.get("investigate") == "accepted"
                        )
                    ):
                        save(dest / f"{hold}-units.json", units)
                        save(dest / f"{hold}-record.json", record(owner, run, None, None, None))
                        gate.touch()
            view = owner.call("run_show", {"run_id": run})
            if (
                getattr(args, "guard_registration", False)
                and any(
                    u["address"] == "read_missing_source" and u["wait_detail"] == "fault"
                    for u in units
                )
                and states.get("read_investigate") == "accepted"
            ):
                break
            if view["status"] == "ended" or view["waiting"]:
                save(dest / "run.json", view)
                if view["status"] == "ended" or (
                    view["waiting"]
                    and any(
                        u["held"]
                        or (
                            getattr(args, "expected_review", False)
                            and u["wait_detail"] == "checkpoint_review"
                        )
                        for u in units
                    )
                ):
                    break
            time.sleep(0.3)
        save(dest / "units.json", list(pages(owner.read, run, "run_units", "units")))
        save(dest / "run.json", owner.call("run_show", {"run_id": run}))
        evidence(owner, run, dest / "execution", name, None)
        require(not check_evidence(dest / "execution"), "Independent output digest check failed")
        final = json.loads((dest / "run.json").read_bytes())
        units = json.loads((dest / "units.json").read_bytes())
        held = any(u["address"] == "prepare_reader" and u["held"] for u in units)
        if name == "handoff-head-race":
            reader = next(u for u in units if u["address"] == "read")
            require(
                reader["held"]
                and reader["attempt"] == 0
                and reader["wait_detail"] == "handoff_revision_mismatch",
                "Reader mismatch did not hold before admission",
            )
        elif name in ("handoff-citation", "handoff-oversize"):
            require(
                held and all(u["attempt"] == 0 for u in units if u["address"] == "read"),
                "Expected writer hold and zero reader attempts",
            )
        elif getattr(args, "expect_steering_stop", False):
            require(
                name == "steering-control"
                and final["result"] == "stopped"
                and not final["accepted"],
                "Addressed stop fence did not close the reader",
            )
        elif getattr(args, "expected_stop", False):
            require(
                final["result"] == "stopped"
                and not final["accepted"]
                and all(u["attempt"] == 0 for u in units if u["address"] in {"reports", "read"}),
                "Person stop did not fence the selected export and its reader",
            )
        elif getattr(args, "guard_registration", False):
            reader = next(u for u in units if u["address"] == "read_missing_source")
            require(
                reader["status"] == "waiting"
                and reader["wait_detail"] == "fault"
                and states.get("read_investigate") == "accepted"
                and not final["accepted"],
                "Unguarded candidate reached reader",
            )
            entries = record(owner, run, [], "read_missing_source/", None)["entries"]
            require(
                any(
                    e["kind"] == "fault"
                    and e["facts"].get("code") == "REGISTRATION_UNVERIFIED"
                    and e["facts"].get("reason") == "checks"
                    for e in entries
                )
                and not any(
                    e["kind"]
                    in {"model_call", "input_opened", "plan_delivered", "output_submitted"}
                    for e in entries
                ),
                "Expected refusal before model access",
            )
            save(dest / "registration-refusal.json", entries)
            hold = owner.read(
                "run_hold",
                {"run_id": run, "address": reader["address"], "attempt": reader["attempt"]},
            )["receipt"]
            require(
                hold["state"] == "pending" and hold["choices"] == ["final_fail"], "Wrong refusal"
            )
            decision = {
                "request_ref": hold["request_ref"],
                "version": hold["version"],
                "choice": "final_fail",
            }
            save(dest / "final-fail.json", owner.call("control_answer", decision))
        elif getattr(args, "expected_review", False):
            require(
                any(u["wait_detail"] == "checkpoint_review" and u["attempt"] == 0 for u in units),
                "The checkpoint did not freeze and release capacity",
            )
        elif getattr(args, "expected_loop", None):
            container = next(row for row in units if row["address"] == "reports")
            reader = next(row for row in units if row["address"] == "read")
            require(
                container["status"] == "rejected"
                and container["held"] == (args.expected_loop == "hold")
                and reader["attempt"] == 0,
                f"Loop exhaustion did not honor {args.expected_loop}",
            )
        elif name != "handoff-optional":
            require(
                final["accepted"] is True, f"Expected an accepted {name} run, saw {final['result']}"
            )
    finally:
        owner.http.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["seed", "check", "run"])
    parser.add_argument(
        "--packet",
        type=Path,
        default=Path(os.environ["DEV_SPECS_DIR"]) / "issues/notes/graph-sessions",
    )
    parser.add_argument(
        "--owner",
        type=Path,
        default=ROOT / "deployments/local/.generated/profile/.missionctl/belllabs-local.json",
    )
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--case")
    parser.add_argument("--holds", type=Path)
    args = parser.parse_args()
    if args.action == "seed":
        provision(args)
        return
    profile = json.loads((args.out / "profiles.json").read_bytes())["author"]["profile_file"]
    author = Client(read_profile_file(Path(profile)))
    try:
        for name, source in documents(args.packet).items():
            if args.case and name != args.case:
                continue
            checked, body = check(args, author, name, source)
            print(
                name,
                checked.get("outcome"),
                [(r["code"], r.get("reason"), r.get("where")) for r in checked.get("refusals", [])][
                    :4
                ],
                flush=True,
            )
            if args.action == "run":
                require(bool(args.case), "Choose one carrier to launch")
                launch(args, author, name, checked, body)
    finally:
        author.http.close()


if __name__ == "__main__":
    main()
