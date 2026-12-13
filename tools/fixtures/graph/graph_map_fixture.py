"""Check, run, and independently reopen Session 2 map arms on the scoped disposable stack."""

import argparse
import base64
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
from tools.dev.runs import Client, NotReady, Refused, check_evidence, evidence, pages
from tools.fixtures.graph.graph_session import ROOT, save
from tools.fixtures.graph.graph_session_two import check, documents
from tools.fixtures.graph.provision_catalog_fixture import OPS, Fixture, require

from mission_control.adapters.local.missionctl_profile import read_profile_file


class MapGateway(Gateway):
    def log_message(self, *args):
        pass

    def decide(self, request):
        messages = request["messages"]
        prompt = "\n".join(content_text(m["content"]) for m in messages if m["role"] == "user")
        calls = [c["function"] for m in messages for c in m.get("tool_calls", ())]
        submitted = sum(c["name"] == "submit_output" for c in calls)
        repairing = "still owed" in prompt and submitted == 1
        if submitted and not (self.server.case == "subgraph-inline-planned" and repairing):
            return None
        field = next(t for t in request["tools"] if t["function"]["name"] == "submit_output")
        names = field["function"]["parameters"]["properties"]["output"]["enum"]
        name = names[0]

        def inline(binding):
            return prompt.split(f"Input {binding}:\n", 1)[1].splitlines()[0]

        if self.server.case == "same-names-in-sibling-scopes":
            if "Input x:\n" in prompt:
                return submission(name, inline("x"))
            if "Input l:\n" in prompt:
                return submission(name, inline("l") + "|" + inline("r"))
            return submission(name, "branch-" + uuid4().hex[:10])
        if self.server.case == "subgraph-inline-planned":
            if name == "fragment":
                if not any(c["name"] == "read_file" for c in calls):
                    return "read_file", {
                        "file_path": re.search(r"File model_files: (\S+)", prompt)[1]
                    }
                fragment = {
                    "key": "write",
                    "kind": "agent",
                    "instruction": "Copy the seed.",
                    "inputs": [{"name": "seed", "from": "inputs.seed"}],
                    "outputs": [{"name": "result", "form": "text", "media_type": "text/plain"}],
                }
                if self.server.arm in {"off-lock", "reject-twice"} and (
                    not repairing or self.server.arm == "reject-twice"
                ):
                    fragment["environment"] = {"model": "model:off_lock@1"}
                elif self.server.arm == "widen" and not repairing:
                    fragment["environment"] = {"capabilities": ["skill:extra@1"]}
                return submission(name, {"stages": [fragment]})
            for binding in ("seed", "result"):
                if f"Input {binding}:\n" in prompt:
                    return submission(name, inline(binding))
                if match := re.search(rf"File {binding}: (\S+)", prompt):
                    replies = [content_text(m["content"]) for m in messages if m["role"] == "tool"]
                    if not replies:
                        return "read_file", {"file_path": match[1]}
                    return submission(
                        name, re.sub(r"^@@ lines \d+-\d+ of \d+ @@\r?\n", "", replies[-1])
                    )
            return submission(name, "fragment-seed-" + uuid4().hex[:10])
        match = re.search(r"Input payload:\n(.*)", prompt)
        if match:
            key = json.JSONDecoder().raw_decode(match[1])[0]["key"]
            # The timeout arm holds the disposable worker before the first call.
            # At this point the pilot call is already recorded.
            if self.server.arm in {"percent29", "percent30"} and key in {"k0", "k1", "k2"}:
                return None
            if self.server.case == "map-all" and self.server.arm == "positive" and key == "a":
                require(self.server.release.wait(120), "b never accepted")
            if self.server.case == "map-deadline" and (key != "a" or self.server.arm == "zero"):
                self.server.release.wait(60)
            if self.server.case == "map-quorum" and self.server.arm == "impossible" and key != "a":
                return None
            if self.server.case == "map-finish" and key == "a":
                self.server.started.wait(60)
            if (self.server.case in {"map-first", "map-finish"} and key != "a") or (
                self.server.case == "map-quorum" and key == "c"
            ):
                self.server.release.wait(60)
                if self.server.case == "map-finish" and key == "c":
                    return None
            return submission(name, key)
        if name == "items":
            if self.server.arm == "duplicate-output":
                return submission(name, [{"key": "x"}, {"key": "x"}])
            return submission(name, [{"key": f"k{i:04d}"} for i in range(1, 2047)])
        return submission(name, prompt.split("Input ", 1)[-1])


def seed(owner, out):
    fixture = Fixture(owner, None, {}, "map-s2-" + uuid4().hex[:10])
    model = yaml.safe_load(
        (
            ROOT
            / "tests/acceptance/data/08_agent_configuration/sdk_gateway/items/model"
            / "release-gateway@1.yaml"
        ).read_bytes()
    )["body"]
    model.update(model="session2-map", base_url="http://127.0.0.1:18922/v1")
    publisher = fixture.mint(
        "publisher",
        "publisher",
        "map-publisher",
        [],
        [
            "model:session2-map",
            "model:session2-wide",
            "model:session2-stagger",
            "schema:planned",
            "skill:extra",
        ],
    )
    author = fixture.mint(
        "author",
        "agent",
        "map-author",
        OPS,
        [
            "model:session2-map",
            "model:session2-wide",
            "model:session2-stagger",
            "provider:deep_agents",
            "transfer_profile:standard",
            "schema:sdk",
            "schema:planned",
            "workflow:echo",
            "skill:extra",
        ],
    )
    save(out / "profiles-v2.json", {"publisher": publisher, "author": author})
    for label in ("first", "repeat"):
        row = fixture.call(
            "publisher",
            "catalog_put",
            {"document": yaml.safe_dump({"ref": "model:session2-map@1", "body": model})},
        )
        save(out / f"seed-{label}.json", row)
        skill = fixture.call(
            "publisher",
            "catalog_put",
            {
                "document": yaml.safe_dump(
                    {
                        "ref": "skill:extra@1",
                        "body": {
                            "files": {
                                "SKILL.md": (
                                    "---\nname: extra\ndescription: Read-only graph "
                                    "fixture capability.\n---\nRead the seed."
                                )
                            }
                        },
                    }
                )
            },
        )
        save(out / f"skill-extra-{label}.json", skill)
        wide = fixture.call(
            "publisher",
            "catalog_put",
            {
                "document": yaml.safe_dump(
                    {
                        "ref": "model:session2-wide@1",
                        "body": {
                            **model,
                            "model": "session2-wide",
                            "base_url": "http://127.0.0.1:18925/v1",
                        },
                    }
                )
            },
        )
        save(out / f"seed-wide-{label}.json", wide)
        stagger = fixture.call(
            "publisher",
            "catalog_put",
            {
                "document": yaml.safe_dump(
                    {
                        "ref": "model:session2-stagger@1",
                        "body": {**model, "cache_prefix_min_bytes": 128},
                    }
                )
            },
        )
        save(out / f"seed-stagger-{label}.json", stagger)
        planned = fixture.call(
            "publisher",
            "catalog_put",
            {
                "document": yaml.safe_dump(
                    {
                        "ref": "schema:planned@1.1",
                        "body": {
                            "document": {
                                "type": "object",
                                "required": ["stages"],
                                "additionalProperties": False,
                                "properties": {"stages": {"type": "array", "items": {}}},
                            }
                        },
                    }
                )
            },
        )
        save(out / f"planned-1.1-{label}.json", planned)
    require(row["hash"] == json.loads((out / "seed-first.json").read_text())["hash"], "Pin moved")


def reopen(client, run, address, output):
    query = {"run_id": run, "address": address, "attempt": 1, "output": output, "revision": 1}
    revision = client.read("run_output", query)["revision"]
    data = bytearray()
    for offset in range(0, revision["size"], 65536):
        block = client.read("run_output_body", query | {"offset": offset, "limit": 65536})
        data.extend(base64.b64decode(block["data_base64"], validate=True))
    require(
        "sha256:" + hashlib.sha256(data).hexdigest() == revision["hash"],
        "Reopened revision differs",
    )
    return revision, (
        json.loads(data)
        if revision["media_type"].split(";")[0] == "application/json"
        else data.decode()
    )


def run(args, out, owner, author, doc, reply, *, port=None, observer=None, gateway=MapGateway):
    require(reply.get("outcome") == "passed", str(reply.get("refusals")))
    server = ThreadingHTTPServer(
        ("127.0.0.1", port or (18925 if args.case == "map-wide" else 18922)), gateway
    )
    server.case = args.case
    server.arm = args.arm
    server.started = threading.Event()
    server.release = threading.Event()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    client = Client(read_profile_file(owner))
    try:
        if args.resume:
            run_id = args.resume
            dest = out / args.case / run_id
            require(
                json.loads((dest / "submit.json").read_bytes())["run_id"] == run_id,
                "Unknown fixture run",
            )
        else:
            seal = author.call(
                "launch_submit",
                {
                    "workflow_id": reply["workflow_id"],
                    "lock_hash": reply["lock"]["hash"],
                    "inputs": {},
                },
                doc,
            )
            run_id = seal["run_id"]
            dest = out / args.case / run_id
            save(dest / "submit.json", seal)
            print(run_id, flush=True)
            plan = client.call("launch_plan", {"run_id": run_id})
            approval = client.call("launch_approval", {"approval_id": seal["approval_id"]})
            signed = {k: plan[k] for k in ("configuration_hash", "plan_hash", "renderer_version")}
            require(
                approval["state"] == "pending" and all(approval[k] == v for k, v in signed.items()),
                "Approval moved",
            )
            save(dest / "plan.json", plan)
            save(
                dest / "approve.json",
                client.call(
                    "launch_approve", signed | {"approval_id": seal["approval_id"], "answer": "yes"}
                ),
            )

            def start():
                save(dest / "start.json", client.call("launch_start", {"run_id": run_id}))

            if args.arm in {"install-after-put-replay", "scope-start-replay"}:
                from tools.fixtures.graph.graph_fragment_fault import start_through_fault

                mode = "scope" if args.arm == "scope-start-replay" else "fragment"
                start_through_fault(run_id, dest, start, mode)
            else:
                start()
        if observer:
            observer.started(run_id, dest)
        end = time.monotonic() + args.timeout
        trace = (
            json.loads((dest / "trace.json").read_bytes())
            if args.resume and (dest / "trace.json").exists()
            else []
        )
        last = None
        while time.monotonic() < end:
            try:
                units = list(pages(client.read, run_id, "run_units", "units"))
                view = client.read("run_show", {"run_id": run_id})
            except NotReady as exc:
                if "does not answer" not in str(exc):
                    raise
                time.sleep(1)
                continue
            # The last unit may settle between pagination and run_show. An ended run
            # has an immutable frontier, so take the final pages from that frontier.
            if view["status"] == "ended":
                units = list(pages(client.read, run_id, "run_units", "units"))
            states = {row["address"]: row["status"] for row in units}
            if states != last:
                if args.case == "map-wide":
                    owners = {r["owner_scope"] for r in units if "item:" in r["address"]}
                    running = [
                        r["address"]
                        for r in units
                        if r["kind"] == "agent" and r["status"] == "running"
                    ]
                    trace.append(
                        {
                            "position": view["position"],
                            "count": len(units),
                            "scope_count": len(owners),
                            "running": running,
                            "accepted_count": sum(v == "accepted" for v in states.values()),
                        }
                    )
                    # Individual pages may observe different decision positions. The
                    # cap is measured from immutable attempt intervals after completion.
                    if owners:
                        require(len(owners) == 11 and len(units) == 2049, "Expansion is incomplete")
                else:
                    trace.append({"position": view["position"], "states": states})
                save(dest / "trace.json", trace)
                last = states
            if sum(bool(r["first_model_call_at"]) and "item:" in r["address"] for r in units) >= 3:
                server.started.set()
            release_key = "a" if args.case == "map-finish" else "b"
            if (
                args.case in {"map-all", "map-quorum", "map-finish"}
                and states.get("fan/item:" + release_key + "/work") == "accepted"
            ):
                server.release.set()
            if view["status"] == "ended" or any(r["held"] for r in units):
                if args.arm == "amend" and any(r["held"] for r in units):
                    require(
                        len(units) == 1 and units[0]["wait_detail"] == "MAP_ITEM_LIMIT",
                        "Limit did not hold the original collection",
                    )
                    query = {
                        "run_id": run_id,
                        "address": "fan",
                        "position": view["position"],
                        "limit": 4,
                    }
                    try:
                        client.call("control_extend_limit", {**query, "position": 0})
                        stale = {"refused": None}
                    except Refused as refusal:  # U23: a stale position is refused, not replied
                        stale = {"refused": list(refusal.codes)}
                    receipt = client.call("control_extend_limit", query)
                    repeated = client.call("control_extend_limit", query)
                    save(
                        dest / "amendment.json",
                        {"stale": stale, "accepted": receipt, "repeat": repeated},
                    )
                    require(
                        stale["refused"] == ["TARGET_CHANGED"]
                        and receipt["state"] == "accepted"
                        and repeated == receipt,
                        "Limit amendment lost its fence",
                    )
                    continue
                break
            time.sleep(5 if args.case == "map-wide" else 0.25)
        save(dest / "run.json", view)
        save(dest / "units.json", units)
        server.release.set()
        evidence(client, run_id, dest / "execution", args.case, None)
        require(not check_evidence(dest / "execution"), "Evidence failed hash check")
        if args.case == "map-over-limit" and args.arm != "amend":
            require(
                len(units) == 1
                and units[0]["held"]
                and units[0]["wait_detail"] == "MAP_ITEM_LIMIT",
                "Expected admission hold",
            )
            return
        if args.arm == "duplicate-output":
            require(
                states.get("plan") == "rejected" and not any("/item:" in addr for addr in states),
                "Duplicate source created a member",
            )
            return
        if (args.case == "map-deadline" and args.arm != "tolerate") or args.arm in {
            "impossible",
            "empty-first",
            "empty-quorum",
            "zero-tolerance",
            "percent29",
        }:
            require(
                view["status"] == "ended" and view["accepted"] is False, "Expected rejected map"
            )
            return
        if args.case == "subgraph-inline-planned" and args.arm == "reject-twice":
            require(
                states.get("planner") == "rejected" and "installed/write" not in states,
                "Fragment admitted",
            )
            return
        require(view.get("accepted") is True, f"Expected accepted {args.case}")
        if args.case == "map-wide":
            events = sorted(
                (time, delta)
                for u in units
                if u["kind"] == "agent"
                for time, delta in ((u["admitted_at"], 1), (u["settled_at"], -1))
                if time
            )
            live = peak = 0
            for _, delta in events:
                live += delta
                peak = max(peak, live)
            require(live == 0 and peak == 3, "Unexpected shared lease peak")
            save(
                dest / "lease-peak.json",
                {"peak": peak, "remaining": live, "intervals": len(events) // 2},
            )
        fresh = Client(read_profile_file(owner))
        try:
            if args.case == "same-names-in-sibling-scopes":
                values = {
                    addr: reopen(fresh, run_id, addr, out_name)
                    for addr, out_name in (
                        ("left/a", "out"),
                        ("left/b", "out"),
                        ("left", "result"),
                        ("right/a", "out"),
                        ("right/b", "out"),
                        ("right", "result"),
                        ("read", "out"),
                    )
                }
                left, right = values["left"][1], values["right"][1]
                require(
                    left != right
                    and all(
                        values[k + "/a"][1] == values[k + "/b"][1] == values[k][1]
                        for k in ("left", "right")
                    )
                    and values["read"][1] == left + "|" + right,
                    "Scope leak",
                )
                save(dest / "independent-results.json", values)
                return
            if args.case == "subgraph-inline-planned":
                values = {
                    addr: reopen(fresh, run_id, addr, out_name)
                    for addr, out_name in (
                        ("inline_group/write", "result"),
                        ("inline_group", "summary"),
                        ("planner", "fragment"),
                        ("installed/write", "result"),
                        ("installed", "summary"),
                        ("read", "out"),
                    )
                }
                require(
                    len({v[1] for k, v in values.items() if k != "planner"}) == 1,
                    "Fragment export mismatch",
                )
                save(dest / "independent-results.json", values)
                if args.arm == "install-after-put-replay":
                    import asyncio
                    from uuid import UUID

                    from tools.fixtures.graph.graph_fragment_fault import verify

                    asyncio.run(verify(UUID(run_id), dest))
                return
            revision, rows = reopen(fresh, run_id, "fan", "results")
            require(
                [row["key"] for row in rows] == sorted(row["key"] for row in rows),
                "Map ordering changed",
            )
            save(dest / "independent-results.json", {"revision": revision, "members": rows})
            actual = [r["status"] for r in rows]
            if args.arm == "scope-start-replay":
                import asyncio
                from uuid import UUID

                from tools.fixtures.graph.graph_fragment_fault import verify_scope

                require(actual == ["accepted"] * 3, "Scope recovery lost a member")
                asyncio.run(verify_scope(UUID(run_id), dest))
            if args.arm == "tolerate":
                require(
                    actual == ["accepted", "timed_out", "timed_out"],
                    f"Wrong deadline rows {actual}",
                )
            if args.arm.startswith("stagger-"):
                from tools.fixtures.graph.graph_stagger_witness import read_stagger

                receipt = observer.stagger(run_id) if observer else read_stagger(run_id)
                save(dest / "stagger.json", receipt)
                triggers = [
                    d["decision"]["witness"]["trigger"]
                    for d in receipt["decisions"]
                    if d["decision"]["witness"]["cause"] == "stagger_release"
                ]
                expected = {"stagger-first-call": "first_model_call", "stagger-timeout": "timeout"}
                if args.arm in expected:
                    require(
                        triggers == [expected[args.arm]] * 2,
                        f"Unexpected stagger releases {triggers}",
                    )
                elif args.arm == "stagger-on":
                    # A cold first call can legitimately miss the five-second window.
                    from datetime import datetime, timedelta

                    pilot = next(
                        a for a in receipt["attempts"] if a["address"] == "fan/item:a/work"
                    )
                    cutoff = datetime.fromisoformat(pilot["admitted_at"]) + timedelta(seconds=5)
                    called = datetime.fromisoformat(pilot["first_model_call_at"])
                    reason = "first_model_call" if called <= cutoff else "timeout"
                    require(
                        triggers == [reason] * 2, f"Expected two {reason} releases, got {triggers}"
                    )
                else:
                    require(
                        args.arm == "stagger-off" and not receipt["decisions"],
                        "Undeclared stagger delayed peers",
                    )
            if args.case == "map-first":
                require(
                    actual == ["accepted", "cancelled", "cancelled"],
                    f"Unexpected first dispositions {actual}",
                )
            if args.case == "map-finish":
                require(
                    actual == ["accepted", "accepted", "failed"],
                    f"Unexpected finish dispositions {actual}",
                )
            if args.arm == "percent30":
                require(
                    actual.count("failed") == 3 and actual.count("accepted") == 7,
                    "Unexpected percentage result",
                )
            if args.arm == "encoded":
                require(
                    [r["key"] for r in rows] == ["a/b", "a:b", "é"]
                    and all(
                        k in states
                        for k in (
                            "fan/item:a%2Fb/work",
                            "fan/item:a%3Ab/work",
                            "fan/item:%C3%A9/work",
                        )
                    ),
                    "Encoded addresses lost their original keys",
                )
        finally:
            fresh.http.close()
    finally:
        server.release.set()
        server.shutdown()
        server.server_close()
        client.http.close()


def map_document(args, source):
    """Render the same installation variant for the CLI and isolated matrix runner."""
    doc = source.replace(b"provider:deep_agents@1", b"provider:deep_agents@0.7.43").replace(
        b"model:scripted@1", b"model:session2-map@1"
    )
    if args.case == "map-finish":
        doc = doc.replace(b"max_concurrency: 2", b"max_concurrency: 3")
    if args.arm == "scope-start-replay":
        variant = yaml.safe_load(doc)
        fan = next(s for s in variant["workflow"]["stages"] if s["kind"] == "map")
        fan["own_scope"] = True
        doc = yaml.safe_dump(variant, sort_keys=False).encode()
    if args.arm.startswith("stagger-"):
        variant = yaml.safe_load(doc.replace(b"model:session2-map@1", b"model:session2-stagger@1"))
        fan = next(s for s in variant["workflow"]["stages"] if s["kind"] == "map")
        fan["stagger"] = args.arm != "stagger-off"
        fan["body"][0]["instruction"] += "\n" + (
            "Read the complete item and preserve its original key. " * 24
        )
        doc = yaml.safe_dump(variant, sort_keys=False).encode()
    if args.arm in {
        "empty-first",
        "empty-quorum",
        "percent29",
        "percent30",
        "zero-tolerance",
        "encoded",
        "duplicate",
        "duplicate-output",
        "tolerate",
    }:
        variant = yaml.safe_load(doc)
        fan = next(s for s in variant["workflow"]["stages"] if s["kind"] == "map")
        if args.arm.startswith("empty-"):
            fan["complete_when"] = "first_accepted" if args.arm == "empty-first" else {"quorum": 2}
        elif args.arm.startswith("percent"):
            fan.update(
                over=[{"key": f"k{i}"} for i in range(10)],
                max_items=10,
                complete_when="all",
                tolerate_failures={"percent": int(args.arm[-2:])},
            )
        elif args.arm == "zero-tolerance":
            fan["tolerate_failures"] = 0
        elif args.arm == "encoded":
            fan["over"] = [{"key": k} for k in ["é", "a:b", "a/b"]]
        elif args.arm == "duplicate":
            fan["over"] = [{"key": "x"}, {"key": "x"}]
        elif args.arm == "duplicate-output":
            variant["workflow"]["stages"].insert(
                0,
                {
                    "key": "plan",
                    "kind": "agent",
                    "instruction": "Submit the fixture items.",
                    "outputs": [{"name": "items", "form": "collection", "schema": "schema:sdk@1"}],
                },
            )
            fan["over"] = "plan.items"
        elif args.arm == "tolerate":
            fan.update(
                complete_when={"deadline": "15s"},
                tolerate_failures={"percent": 100},
                max_concurrency=1,
            )
        doc = yaml.safe_dump(variant, sort_keys=False, allow_unicode=True).encode()
    if args.case == "subgraph-inline-planned":
        doc = doc.replace(b"schema:planned@1", b"schema:planned@1.1")
        if args.arm == "widen":
            variant = yaml.safe_load(doc)
            group = variant["workflow"]["stages"]
            group[0]["body"][0]["environment"] = {"capabilities": ["skill:extra@1"]}
            next(s for s in group if s["key"] == "installed")["environment"] = {"capabilities": []}
            doc = yaml.safe_dump(variant, sort_keys=False).encode()
    if args.case == "map-wide":
        doc = doc.replace(b"model:session2-map@1", b"model:session2-wide@1")
    return doc


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["seed", "check", "run"])
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--case", default="map-all")
    parser.add_argument("--arm", default="positive")
    parser.add_argument("--resume", help="Resume serving and observing this retained run")
    parser.add_argument("--timeout", type=int, default=160)
    args = parser.parse_args()
    out = args.out
    owner = ROOT / "deployments/local/.generated/profile/.missionctl/belllabs-local.json"
    if args.action == "seed":
        seed(owner, out)
        return
    author = Client(
        read_profile_file(
            Path(
                json.loads(
                    (
                        out / "profiles-v2.json"
                        if (out / "profiles-v2.json").exists()
                        else out / "profiles.json"
                    ).read_text()
                )["author"]["profile_file"]
            )
        )
    )
    source = documents(Path(os.environ["DEV_SPECS_DIR"]) / "issues/notes/graph-sessions")[args.case]
    try:
        doc = map_document(args, source)
        dest = out / "checks" / uuid4().hex / args.case
        check(author, source, dest, "source")
        reply = check(author, doc, dest, "installed")
        print(
            args.case,
            reply.get("outcome"),
            [(r["code"], r["where"]) for r in reply.get("refusals", [])][:8],
            flush=True,
        )
        if args.action == "run":
            run(args, out, owner, author, doc, reply)
    finally:
        author.http.close()


if __name__ == "__main__":
    main()
