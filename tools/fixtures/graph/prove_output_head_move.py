"""Move an accepted head during a real receiver's admission and reopen both sides."""

import argparse
import base64
import json
import os
import re
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit
from uuid import uuid4

import psycopg
import yaml
from psycopg.types.json import Jsonb
from tests.conformance.fixtures.sdk_chat_gateway import Gateway, content_text
from tools.dev.runs import Client
from tools.dev.stack import find_process_ids
from tools.fixtures.graph.graph_session import check, launch, save
from tools.fixtures.graph.provision_catalog_fixture import OPS, ROOT, Fixture, require

from mission_control.adapters.local.missionctl_profile import read_profile_file
from mission_control.domain.engine.canonical_json import hash_bytes
from mission_control_db_contract.disposable import (
    find_admin_url,
    find_superuser_url,
    replace_database,
)

SQL = {
    label: statement.strip()
    for part in (Path(__file__).with_name("output_review_fixture.sql"))
    .read_text(encoding="utf-8")
    .split("-- ")
    if part.strip()
    for label, statement in [part.split("\n", 1)]
}


class SourceGateway(Gateway):
    reached = threading.Event()
    release = threading.Event()
    late_reached = threading.Event()
    late_release = threading.Event()
    markers = ("draft-" + uuid4().hex, "selected-" + uuid4().hex, "replacement-" + uuid4().hex)

    @classmethod
    def decide(cls, request):
        messages = request["messages"]
        prompt = "\n".join(
            content_text(m["content"])
            for m in messages
            if m["role"] in ("user", "system", "developer")
        )
        calls = [c["function"] for m in messages for c in m.get("tool_calls", [])]
        declared = next(
            t["function"]["parameters"]["properties"]["output"]["enum"]
            for t in request["tools"]
            if t["function"]["name"] == "submit_output"
        )
        if "done" in declared:
            steps = [
                ("write_file", {"file_path": "/r1", "content": cls.markers[0]}),
                ("submit_output", {"output": "report", "value": "/r1", "stated": {}}),
                ("write_file", {"file_path": "/r2", "content": cls.markers[1]}),
                ("submit_output", {"output": "report", "value": "/r2", "stated": {}}),
                ("submit_output", {"output": "done", "value": "complete", "stated": {}}),
            ]
            return steps[len(calls)] if len(calls) < len(steps) else None
        if "Read the current selected" in prompt:
            cls.late_reached.set()
            require(cls.late_release.wait(timeout=55), "Second review timed out")
        elif "Review the selected" in prompt or not cls.release.is_set():
            cls.reached.set()
            require(cls.release.wait(timeout=90), "Person edit fixture timed out")
        if not calls:
            return "open_reference", {
                "reference": re.search(r"Reference report: (\S+)", prompt).group(1)
            }
        observed = json.loads(next(m["content"] for m in messages if m["role"] == "tool"))[
            "content"
        ]
        return "submit_output", {"output": "observed", "value": observed, "stated": {}}


def invite(person, run, parent, digest, address="review"):
    request = uuid4()
    choice = f"edit:{parent}:{digest}"
    database = urlsplit(find_admin_url(ROOT)).path.lstrip("/")
    with (
        psycopg.connect(
            replace_database(find_superuser_url(ROOT), database), autocommit=True
        ) as conn,
        conn.transaction(),
    ):
        tenant, reviewer = conn.execute(SQL["read_sponsor"], (run,)).fetchone()
        conn.execute(SQL["scope_transaction"], (str(tenant),))
        conn.execute(
            SQL["invite_reviewer"],
            (
                tenant,
                request,
                run,
                address,
                reviewer,
                "Replace the displayed file with these reviewed bytes?",
                Jsonb([choice, "decline"]),
            ),
        )
    fields = {"request_ref": str(request), "version": 1, "choice": choice}
    answer = person.call("control_answer", fields)["receipt"]
    require(answer["state"] == "answered", "Person did not approve edit")
    return str(request), answer


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--restart", choices=["scheduler", "work", "none"], default="scheduler")
    parser.add_argument("--binding", type=Path)
    parser.add_argument("--judge", action="store_true")
    args = parser.parse_args()
    owner = ROOT / "deployments/local/.generated/profile/.missionctl/belllabs-local.json"
    name = "reviewed-edit-judge" if args.judge else "revision-head-move"
    opts = SimpleNamespace(out=args.out, owner=owner, holds=None)
    f = Fixture(owner, None, {}, ("s2-edit-" + uuid4().hex[:6] + "-") if args.judge else "s1-head-")
    ref = "model:head-review@1"
    body = yaml.safe_load(
        (
            ROOT
            / "tests/acceptance/data/08_agent_configuration/sdk_gateway"
            / "items/model/release-gateway@1.yaml"
        ).read_bytes()
    )["body"]
    body.update(model="head-review", base_url="http://127.0.0.1:18916/v1")
    f.mint("publisher", "publisher", "issuer", [], ["model:head-review"])
    f.mint(
        "author",
        "agent",
        "author",
        OPS,
        ["model:head-review", "provider:deep_agents", "transfer_profile:standard"]
        + (["model:scripted-judge", "rubric:report", "schema:check_result"] if args.judge else []),
    )
    f.call("publisher", "catalog_put", {"document": yaml.safe_dump({"ref": ref, "body": body})})
    author = Client(read_profile_file(f.profiles["author"]))
    person = Client(read_profile_file(owner))
    inp = {"name": "report", "from": "source.report", "placement": "reference"}
    observed = [{"name": "observed", "form": "text", "media_type": "text/plain"}]
    doc = {
        "manifest_version": 1,
        "workflow": {
            "key": "output_head_move",
            "transfer": {"profile": "transfer_profile:standard@1"},
            "environment": {"provider": "provider:deep_agents@0.7.43", "model": ref},
            "stages": [
                {
                    "key": "source",
                    "kind": "agent",
                    "instruction": "Publish a draft and corrected file before finishing.",
                    "outputs": [
                        {
                            "name": "report",
                            "form": "file",
                            "media_type": "text/plain",
                            "max_bytes": 1024,
                        },
                        {"name": "done", "form": "text", "media_type": "text/plain"},
                    ],
                },
                {
                    "key": "review",
                    "kind": "agent",
                    "instruction": "Review the selected file and return exactly the opened bytes.",
                    "inputs": [inp],
                    "outputs": observed,
                },
                {
                    "key": "later",
                    "kind": "agent",
                    "after": ["review"],
                    "instruction": (
                        "Read the current selected file and return exactly the opened bytes."
                    ),
                    "inputs": [inp],
                    "outputs": observed,
                },
            ],
        },
    }
    if args.judge:
        doc["workflow"]["stages"].append(
            {
                "key": "rejudge",
                "kind": "agent",
                "after": ["later"],
                "role": "judge",
                "rubric": "rubric:report@1",
                "environment": {"model": "model:scripted-judge@1"},
                "instruction": (
                    "Apply the rubric to this exact edited subject and "
                    "identify the revision in each finding."
                ),
                "inputs": [{"name": "subject", "from": "source.report", "placement": "file"}],
                "outputs": [
                    {"name": "result", "form": "structured", "schema": "schema:check_result@1"}
                ],
            }
        )
    checked, submitted = check(
        opts, author, name, yaml.safe_dump(json.loads(json.dumps(doc)), sort_keys=False).encode()
    )
    require(checked["outcome"] == "passed", str(checked.get("refusals")))
    server = ThreadingHTTPServer(("127.0.0.1", 18916), SourceGateway)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            job = pool.submit(launch, opts, author, name, checked, submitted)
            try:
                require(SourceGateway.reached.wait(45), "Review never reached its pinned plan")
                submissions = sorted(
                    (args.out / name).glob("*/submit.json"), key=lambda path: path.stat().st_mtime
                )
                run = json.loads(submissions[-1].read_bytes())["run_id"]
                dest = args.out / name / run
                req = {
                    "run_id": run,
                    "address": "source",
                    "output": "report",
                    "attempt": 1,
                    "revision": 2,
                }
                r1 = person.read("run_output", req | {"revision": 1})["revision"]
                r2 = person.read("run_output", req)["revision"]
                require(
                    r1["acceptance_position"] is None and r2["acceptance_position"] is not None,
                    "Wrong initial selection",
                )
                data = SourceGateway.markers[2].encode()
                invite_ref, answer = invite(person, run, r2["revision_id"], hash_bytes(data))
                edit = {
                    "request_ref": invite_ref,
                    "displayed_revision": r2["revision_id"],
                    "data_base64": base64.b64encode(data).decode(),
                }
                changed = person.call("control_edit_output", edit)["receipt"]
                save(dest / "edit.json", {"answer": answer, "reply": changed})
                require(changed["state"] == "edited", str(changed))
                identical = person.call("control_edit_output", edit)["receipt"]
                conflict = person.call(
                    "control_edit_output",
                    edit | {"data_base64": base64.b64encode(b"different").decode()},
                )["receipt"]
                require(
                    identical == changed and conflict["state"] == "operation_conflict",
                    "Edit replay moved",
                )
                stale_ref, _ = invite(person, run, r2["revision_id"], hash_bytes(data))
                stale = person.call("control_edit_output", edit | {"request_ref": stale_ref})[
                    "receipt"
                ]
                require(stale["state"] == "stale_head", "Old display replaced the head")
                r3 = person.read("run_output", req | {"revision": 3})["revision"]
                require(
                    r3["edited_parent"] == r2["revision_id"] and r3["hash"] == hash_bytes(data),
                    "Edited revision mismatch",
                )
                old_pids = new_pids = []
                restart_log = None
                if args.restart != "none":
                    restart = [sys.executable, "tools/dev/stack.py", "restart", args.restart]
                    if args.restart == "work" and args.binding:
                        restart += ["--set", "MC_KNOWLEDGE_BINDING_FILE=" + str(args.binding)]
                    old_pids = find_process_ids(args.restart)
                    restart_result = subprocess.run(
                        restart,
                        cwd=ROOT,
                        text=True,
                        capture_output=True,
                        timeout=65,
                        env={**os.environ, "DEV_LEDGER_DIR": str(owner.parent.parent)},
                        check=True,
                    )
                    new_pids = find_process_ids(args.restart)
                    require(
                        bool(old_pids and new_pids) and set(old_pids).isdisjoint(new_pids),
                        "Restart did not replace the process",
                    )
                    restart_log = (restart_result.stdout + restart_result.stderr).strip()
                save(
                    dest / "revisions.json",
                    {
                        "r1": r1,
                        "r2": r2,
                        "r3": r3,
                        "original_edit": changed,
                        "authorized_retry": identical,
                        "conflicting_retry": conflict,
                        "stale_display": stale,
                        "restart": args.restart,
                        "restart_result": restart_log,
                        "before_pids": old_pids,
                        "after_pids": new_pids,
                    },
                )
            finally:
                SourceGateway.release.set()
            try:
                require(SourceGateway.late_reached.wait(45), "Later reviewer did not receive r3")
                final_data = ("second-edited-" + uuid4().hex).encode()
                ref4, answer4 = invite(
                    person, run, r3["revision_id"], hash_bytes(final_data), "later"
                )
                edit4 = {
                    "request_ref": ref4,
                    "displayed_revision": r3["revision_id"],
                    "data_base64": base64.b64encode(final_data).decode(),
                }
                r4 = person.call("control_edit_output", edit4)["receipt"]
                historical = person.call("control_edit_output", edit)["receipt"]
                require(
                    r4["state"] == "edited" and r4["revision"] == 4 and historical == changed,
                    "First reviewed edit failed authorized replay after the second edit",
                )
                save(
                    dest / "historical-edit-replay.json",
                    {
                        "r4": r4,
                        "r4_answer": answer4,
                        "r3_original": changed,
                        "r3_replayed_after_r4": historical,
                    },
                )
            finally:
                SourceGateway.late_release.set()
            job.result()
            if args.judge:
                actual = person.read(
                    "run_output",
                    req | {"address": "rejudge", "output": "result", "revision": 1},
                )["revision"]
                assessed = actual["stated"]["assessment"]
                require(
                    all(
                        row["evidence_refs"] == [r4["revision_id"]] for row in assessed["findings"]
                    ),
                    "Judge failed to cite the person-edited revision",
                )
                frozen = person.read("run_output_body", req | {"revision": 4})
                require(
                    base64.b64decode(frozen["data_base64"]) == final_data,
                    "Edited revision did not reopen",
                )
                save(
                    dest / "independent-rejudge.json",
                    {"edited": r4, "assessed": actual, "opened": frozen},
                )
                (dest / "person-reviewed.txt").write_bytes(final_data)
            for address, expected in (
                ("review", SourceGateway.markers[1]),
                ("later", SourceGateway.markers[2]),
            ):
                body = person.read(
                    "run_output_body",
                    req | {"address": address, "output": "observed", "revision": 1},
                )
                require(
                    base64.b64decode(body["data_base64"]).decode() == expected,
                    f"{address}: selected bytes moved",
                )
                save(dest / f"{address}-opened-result.json", body)
    finally:
        SourceGateway.release.set()
        SourceGateway.late_release.set()
        server.shutdown()
        server.server_close()
        person.http.close()
        author.http.close()


if __name__ == "__main__":
    main()
