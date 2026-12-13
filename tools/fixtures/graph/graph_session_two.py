"""Check the Session 2 atlas against the scoped installation and preserve each reply."""

import argparse
import hashlib
import json
import os
import re
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from tools.dev.runs import Client
from tools.fixtures.graph.graph_session import ROOT, checked_reply, save
from tools.fixtures.graph.provision_catalog_fixture import require

from mission_control.adapters.local.missionctl_profile import read_profile_file


def documents(packet):
    register = (packet / "fixtures.md").read_text(encoding="utf-8")
    rows = register.split("## Checkpoint 2.1", 1)[1].split("## Checkpoint 3.1", 1)[0]
    names = re.findall(r"^\| \x60([^\x60]+)\x60 \|", rows, re.MULTILINE)
    atlas = re.split(rb"(?m)^---[ \t]*\r?\n", (packet / "atlas.yml").read_bytes())[1:]
    docs = {s.split(b" |", 1)[0][2:].decode(): s for s in atlas}
    require(len(names) == len(set(names)) == 44, "Session 2 register has changed")
    return {name: docs[name] for name in names}


def check(author, body, folder, name):
    request = str(uuid4())
    response = author.http.post(
        "/v1/acts/workflow_compose",
        headers={"MC-Request-Id": request},
        files={"manifest": ("manifest.yaml", body), "request": (None, "{}", "application/json")},
    )
    env = response.json()
    reply = checked_reply(env)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / (name + ".yaml")).write_bytes(body)
    save(
        folder / (name + ".json"),
        {
            "request_id": request,
            "sha256": hashlib.sha256(body).hexdigest(),
            "status": response.status_code,
            "reply": reply,
        },
    )
    return reply


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["check", "seed", "run", "reopen"])
    parser.add_argument("--case", default="02-research-to-synthesis")
    parser.add_argument("--run-id")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--profiles", type=Path)
    args = parser.parse_args()
    packet = Path(os.environ["DEV_SPECS_DIR"]) / "issues/notes/graph-sessions"
    docs = documents(packet)
    owner = ROOT / "deployments/local/.generated/profile/.missionctl/belllabs-local.json"
    if args.action == "seed":
        from tools.fixtures.graph.graph_research_fixture import provision

        provision(args.out, owner)
        return
    if args.action == "reopen":
        from tools.fixtures.graph.graph_research_fixture import reopen

        require(args.run_id, "Specify the accepted run to reopen")
        reopen(owner, args.run_id, args.out)
        return
    profile = json.loads((args.profiles or args.out / "profiles.json").read_bytes())
    author = Client(read_profile_file(Path(profile["author"]["profile_file"])))
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    try:
        for name, body in docs.items():
            if args.case not in (name, "all"):
                continue
            folder = args.out / "checks" / stamp / name
            check(author, body, folder, "source")
            installed = body.replace(b"provider:deep_agents@1", b"provider:deep_agents@0.7.43")
            if name in ("02-research-to-synthesis", "echo", "parallel-roots", "covered-call"):
                installed = installed.replace(b"model:scripted@1", b"model:research-synthesis@1")
            if name == "parallel-roots":
                installed = installed.replace(
                    b"  environment:", b"  environment:\n    max_sessions: 3"
                )
            reply = check(author, installed, folder, "installed")
            print(
                name,
                reply.get("outcome"),
                [(r["code"], r.get("where")) for r in reply.get("refusals", [])][:4],
                flush=True,
            )
            if args.action == "run":
                require(
                    args.case
                    in ("02-research-to-synthesis", "parallel-roots", "echo", "covered-call"),
                    "Choose one supported fixture",
                )
                from tools.fixtures.graph.graph_research_fixture import run

                run(args.out, owner, author, name, installed, reply)
        require(args.case == "all" or args.case in docs, "Unknown fixture heading")
    finally:
        author.http.close()


if __name__ == "__main__":
    main()
