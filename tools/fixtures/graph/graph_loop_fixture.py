"""Provision a local loop model or check/launch a selected chapter 12 loop carrier."""

import argparse
import hashlib
import json
import os
import re
from pathlib import Path
from uuid import uuid4

import yaml
from tools.dev.runs import Client
from tools.fixtures.graph.graph_session import checked_reply, launch, save
from tools.fixtures.graph.provision_catalog_fixture import OPS, ROOT, Fixture, require

from mission_control.adapters.local.missionctl_profile import read_profile_file


def seed(args):
    f = Fixture(args.owner, None, {}, "s2-loop-" + uuid4().hex[:8] + "-")
    model = yaml.safe_load(
        (
            ROOT
            / "tests/acceptance/data/08_agent_configuration/sdk_gateway/items/model"
            / "release-gateway@1.yaml"
        ).read_bytes()
    )["body"]
    model.update(model="session2-loop", base_url="http://127.0.0.1:18934/v1")
    items = {"model:session2-loop@1": model}
    if args.action == "seed-course":
        items = {"model:course-writer@1": {**model, "model": "session2-course-writer"}}
    if args.action == "seed-judge":
        items = {
            "model:scripted-judge@1": {
                **model,
                "model": "session2-independent-judge",
                "base_url": "http://127.0.0.1:18935/v1",
                "vendor": "fixture-assessor",
                "family": "scripted-assessment",
            },
            "rubric:report@1": {
                "acceptance_version": 1,
                "dimensions": [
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
                ],
            },
        }
    profiles = {
        "publisher": f.mint(
            "publisher", "publisher", "loop-publisher", [], [ref.split("@", 1)[0] for ref in items]
        )
    }
    for label in ("first", "repeat"):
        put = {
            ref: f.call(
                "publisher", "catalog_put", {"document": yaml.safe_dump({"ref": ref, "body": body})}
            )
            for ref, body in items.items()
        }
        save(args.out / (args.action + "-" + label + ".json"), put)
    first = json.loads((args.out / (args.action + "-first.json")).read_bytes())
    require(all(put[r]["hash"] == first[r]["hash"] for r in items), "seed moved")
    profiles["author"] = f.mint(
        "author",
        "agent",
        "loop-author",
        OPS,
        [
            "model:session2-loop",
            "provider:deep_agents",
            "transfer_profile:standard",
            "schema:check_result",
            "operator:validate",
            "schema:text",
            "schema:boolean",
            "model:scripted-judge",
            "model:course-writer",
            "rubric:report",
        ],
    )
    save(
        args.out
        / (
            {"seed-judge": "judge-profiles.json", "seed-course": "course-profiles.json"}.get(
                args.action, "profiles.json"
            )
        ),
        profiles,
    )


def run(args):
    packet = Path(os.environ["DEV_SPECS_DIR"]) / "issues/notes/graph-sessions/atlas.yml"
    if args.case == "steering-control":
        body = (Path(__file__).with_name("graph_steering_control.yaml")).read_bytes()
    else:
        body = next(
            section
            for section in re.split(rb"(?m)^---[ \t]*\r?\n", packet.read_bytes())
            if section.startswith(("# " + args.case + " |").encode())
        )
    candidate = body.replace(b"provider:deep_agents@1", b"provider:deep_agents@0.7.43").replace(
        b"model:scripted@1", b"model:session2-loop@1"
    )
    name = args.case
    args.expected_review = args.case == "loop-review" or args.arm == "review-only"
    if args.arm:
        doc = yaml.safe_load(candidate)
        host = doc["workflow"]["stages"][0]
        if args.arm == "same-model" and args.case == "loop-goal":
            host["body"][1]["environment"]["model"] = "model:session2-loop@1"
        elif args.arm == "review-only" and args.case == "course_publish":
            doc["workflow"]["stages"] = [
                s for s in doc["workflow"]["stages"] if s["kind"] != "effect"
            ]
            doc["workflow"]["environment"]["model"] = "model:session2-loop@1"
        elif args.arm == "best-tie" and args.case == "loop-optimizer":
            host["until"] = "check.ok && verify.score >= 100"
        elif args.arm == "cap-hold" and args.case == "loop-repeat":
            host["max_iterations"] = 1
            host["on_exhausted"] = args.expected_loop = "hold"
        elif args.arm == "authority-stop" and args.case == "loop-repeat":
            host["body"][1]["instruction"] += " FENCE_WITNESS"
            host["body"][1]["outputs"].append(
                {"name": "guard", "form": "text", "media_type": "text/plain"}
            )
            args.expected_stop = True
        elif args.arm in ("flat-reject", "flat-hold") and args.case == "loop-repeat":
            host["body"][0]["inputs"] = []
            host["patience"] = 1
            host["on_exhausted"] = args.expected_loop = args.arm.split("-")[1]
        else:
            raise ValueError("This variation belongs to a different carrier")
        name += "-" + args.arm
        doc["workflow"]["key"] = name
        candidate = yaml.safe_dump(doc, sort_keys=False).encode()
    profile = args.author or Path(
        json.loads((args.out / "profiles.json").read_bytes())["author"]["profile_file"]
    )
    author = Client(read_profile_file(profile))
    try:
        rid = uuid4().hex
        dest = args.out / name / "checks" / rid
        dest.mkdir(parents=True)
        (dest / "source.yaml").write_bytes(body)
        (dest / "installed.yaml").write_bytes(candidate)
        raw = author.http.post(
            "/v1/acts/workflow_compose",
            headers={"MC-Request-Id": rid},
            files={
                "manifest": ("manifest.yaml", candidate),
                "request": (None, "{}", "application/json"),
            },
        )
        try:
            envelope = raw.json()
        except ValueError:
            save(
                dest / "http-failure.json",
                {"status": raw.status_code, "body": raw.text[:2000], "request": rid},
            )
            raise RuntimeError(
                f"workflow_compose returned HTTP {raw.status_code}, see {dest}"
            ) from None
        reply = checked_reply(envelope)
        save(
            dest / "check.json",
            {
                "request": rid,
                "profile": profile.stem,
                "reply": reply,
                "source_sha256": hashlib.sha256(body).hexdigest(),
                "installed_sha256": hashlib.sha256(candidate).hexdigest(),
            },
        )
        print(
            reply.get("outcome"), [(r["code"], r["where"]) for r in reply.get("refusals", [])][:8]
        )
        if args.action == "run":
            launch(args, author, name, reply, candidate)
    finally:
        author.http.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["seed", "seed-judge", "seed-course", "check", "run"])
    parser.add_argument("--case", default="loop-repeat")
    parser.add_argument("--expect-steering-stop", action="store_true")
    parser.add_argument("--author", type=Path)
    parser.add_argument(
        "--arm",
        choices=[
            "best-tie",
            "flat-hold",
            "flat-reject",
            "review-only",
            "cap-hold",
            "authority-stop",
            "same-model",
        ],
    )
    parser.add_argument(
        "--owner",
        type=Path,
        default=ROOT / "deployments/local/.generated/profile/.missionctl/belllabs-local.json",
    )
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    args.holds = None
    if args.action.startswith("seed"):
        seed(args)
    else:
        run(args)


if __name__ == "__main__":
    main()
