"""Operator walk for MCB-25, after gateway routing and worker placements are available."""

import argparse
import asyncio
import json
from hashlib import sha256
from http.server import ThreadingHTTPServer
from importlib.metadata import version
from pathlib import Path

import yaml
from tests.acceptance import sdk_research_walk
from tests.acceptance.catalog_seal_walk import reopen
from tests.acceptance.test_01_architecture import held_contract_version
from tests.acceptance.test_08_agent_configuration import (
    DATA,
    ROOT,
    command,
    database,
    read_env,
    run_dev,
)
from tests.conformance.fixtures.sdk_chat_gateway import Gateway, documents_from, records_from
from tools.dev.runs import open_client


def dev_json(*args, profile=None):
    done = run_dev(*map(str, args), "--profile", profile or read_env()["MC_INSTALLATION"])
    assert done.returncode == 0, (done.stdout, done.stderr)
    return json.loads(done.stdout)


def opened_tool(run, address, profile=None):
    parts = []
    offset = 0
    while True:
        page = command(
            "run",
            "entry",
            "--run-id",
            run,
            "--address",
            address,
            "--offset",
            offset,
            "--limit",
            32000,
            "--profile",
            profile or read_env()["MC_INSTALLATION"],
        )
        assert page["state"] == "present" and page["text"] is not None
        parts.append(page["text"])
        if page["next"] is None:
            return json.loads("".join(parts))
        assert page["next"] > offset
        offset = page["next"]


def submit(manifest, destination, profile=None):
    seal = dev_json("send", manifest, "--no-approve", profile=profile)
    assert seal["started"] is False
    out = destination / seal["run_id"]
    out.mkdir(parents=True)
    (out / "submitted.json").write_text(json.dumps(seal, indent=2), encoding="utf-8")
    (out / "manifest.yaml").write_bytes(manifest.read_bytes())
    return seal


def submission_for_run(run, document):
    payload = document.get("result", document)
    payload = payload.get("structuredContent", payload)
    if payload.get("refusals"):
        raise ValueError("Coordinator submission was refused")
    reply = payload.get("reply", payload)
    if reply.get("run_id") != run:
        raise ValueError("Submission receipt belongs to a different run")
    return {
        k: reply[k]
        for k in ("run_id", "workflow_id", "approval_id", "configuration_hash", "plan_hash")
    } | ({"lock_hash": reply["lock_hash"]} if "lock_hash" in reply else {})


def approve_start(run, destination, profile=None, *, ac3=False, submission=None):
    out = destination / run
    receipt_file = submission or (out / "submitted.json")
    seal = submission_for_run(run, json.loads(receipt_file.read_bytes()))
    out.mkdir(parents=True, exist_ok=True)
    env = read_env()
    with database(env) as conn:
        tenant, stage_hashes, lock_hash = conn.execute(
            "SELECT tenant_id, stage_configurations, lock_hash "
            "FROM mission_control.effective_run_configuration WHERE run_id=%s",
            (run,),
        ).fetchone()
    if seal.get("lock_hash", lock_hash) != lock_hash:
        raise ValueError("Submitted lock differs from the sealed run")
    seal["lock_hash"] = lock_hash
    (stage_hash,) = stage_hashes.values()
    cfg = asyncio.run(reopen(env, tenant, stage_hash))
    model = cfg["model"]["body"]
    if ac3:
        if cfg["model"]["ref"] != "model:ac-proof@1" or model["kind"] != "scripted":
            raise ValueError("AC-3 requires the scripted AC-3 model")
    elif model["kind"] != "gateway" or model["base_url"] != "http://127.0.0.1:8796/v1":
        raise ValueError("Fixture approval requires the local SDK gateway")
    allowed = {f"http://127.0.0.1:{port}/mcp" for _, port, _ in sdk_research_walk.SERVICES}
    if ac3:
        allowed = {"http://127.0.0.1:8791/mcp"}
    if any(server["url"] not in allowed or server["headers"] for server in cfg["mcp_servers"]):
        raise ValueError("Fixture approval requires local credential-free MCP sources")
    client = open_client(profile or env["MC_INSTALLATION"])
    if client.profile.server.rstrip("/") != env["MC_API_URL"].rstrip("/"):
        client.http.close()
        raise ValueError("Approval profile belongs to another installation")
    try:
        plan = client.call("launch_plan", {"run_id": run})
        approval = client.call("launch_approval", {"approval_id": seal["approval_id"]})
        if approval["run_id"] != run or any(
            seal[key] != plan[key] or seal[key] != approval[key]
            for key in ("configuration_hash", "plan_hash")
        ):
            raise ValueError("Saved submission disagrees with the pending launch and its approval")
        if submission is not None:
            (out / "submitted.json").write_text(json.dumps(seal, indent=2), encoding="utf-8")
        (out / "plan.json").write_text(json.dumps(plan, indent=2), encoding="utf-8")
        answer = client.call(
            "launch_approve",
            {key: seal[key] for key in ("approval_id", "configuration_hash", "plan_hash")}
            | {"renderer_version": plan["renderer_version"], "answer": "yes"},
        )
        (out / "approval.json").write_text(json.dumps(answer, indent=2), encoding="utf-8")
        with database(env) as conn:
            (entries,) = conn.execute(
                "SELECT entries FROM mission_control.lock WHERE hash=%s", (seal["lock_hash"],)
            ).fetchone()
        approved_lock = {
            "run_id": run,
            "approval_id": seal["approval_id"],
            "state": answer["state"],
            "lock_hash": seal["lock_hash"],
            "configuration_hash": seal["configuration_hash"],
            "plan_hash": seal["plan_hash"],
            "stage_configuration_hash": stage_hash,
            "pins": [{"ref": row["exact"], "hash": row["hash"]} for row in entries.values()],
        }
        (out / "approved-lock.json").write_text(
            json.dumps(approved_lock, indent=2), encoding="utf-8"
        )
        start = client.call("launch_start", {"run_id": run})
        (out / "start.json").write_text(json.dumps(start, indent=2), encoding="utf-8")
    finally:
        client.http.close()


def verify(seal, destination, server=None, search_server=None, profile=None):
    profile = profile or read_env()["MC_INSTALLATION"]
    run = seal["run_id"]
    out = destination / run
    with database(read_env()) as conn:
        (locked,) = conn.execute(
            "SELECT entries FROM mission_control.lock WHERE hash=%s", (seal["lock_hash"],)
        ).fetchone()
    remote = {
        row["exact"]: row["tool_definitions"]
        for row in locked.values()
        if row["exact"].startswith("mcp_server:")
    }
    finished = run_dev("watch", run, "--timeout", "120", "--profile", profile)
    exported = dev_json(
        "evidence",
        run,
        "--out",
        out,
        "--objective",
        "Research three SDKs and retain release source IDs.",
        profile=profile,
    )
    assert not exported["disagree"]
    evidence = json.loads((out / "receipt.json").read_bytes())
    (out / "watch.jsonl").write_text(finished.stdout, encoding="utf-8")
    assert finished.returncode == 0, (finished.stdout, finished.stderr)
    assert evidence["run"]["result"] == "completed" and evidence["run"]["accepted"]
    (report,) = evidence["outputs"]
    assert report["matches"]
    rows = json.loads((out / report["file"]).read_bytes())["sdks"]
    entries = dev_json("record", run, profile=profile)["entries"]
    (out / "record.json").write_text(json.dumps(entries, indent=2), encoding="utf-8")
    (session,) = [row for row in entries if row["kind"] == "session_started"]
    header = opened_tool(run, session["address"], profile)
    (out / "session-started.json").write_text(json.dumps(header, indent=2), encoding="utf-8")
    assert any(e["kind"] == "skill_loaded" for e in entries)
    assert any(e["kind"] == "hook_ran" and e["facts"]["outcome"] == "refused" for e in entries)
    (reader,) = [
        e
        for e in entries
        if e["kind"] == "tool_call"
        and e["facts"]["tool"].startswith("mcp__")
        and e["facts"]["tool"].endswith("__read")
    ]
    requested_tool = reader["facts"]["tool"]
    reader_name = requested_tool.split("__")[1]
    assert any(ref.startswith(f"mcp_server:{reader_name}@") for ref in remote)
    if server is not None:
        assert reader_name == server
    search_tools = [
        e["facts"]["tool"]
        for e in entries
        if e["kind"] == "tool_call"
        and e["facts"]["tool"].startswith("mcp__")
        and e["facts"]["tool"].endswith("__search")
    ]
    if search_server is not None:
        assert search_tools == [f"mcp__{search_server}__search"]
    if search_tools:
        (search_name,) = search_tools
        search_server = search_name.split("__")[1]
        assert any(ref.startswith(f"mcp_server:{search_server}@") for ref in remote)
    if server is not None:
        expected = {server} | ({search_server} if search_server else set())
        assert {ref.split(":", 1)[1].split("@")[0] for ref in remote} == expected
    assert reader["facts"]["status"] == "ok"
    read = opened_tool(run, reader["address"], profile)
    assert read["arguments"] == {"collection": "releases"}
    if search_server:
        (search,) = [
            entry
            for entry in entries
            if entry["kind"] == "tool_call"
            and entry["facts"]["tool"] == f"mcp__{search_server}__search"
        ]
        result = opened_tool(run, search["address"], profile)
        assert {row["collection"] for row in records_from(result["result"], "results")} == {
            read["arguments"]["collection"]
        }
    (out / "tool-reply.json").write_text(json.dumps(read, indent=2), encoding="utf-8")
    observed = documents_from(read["result"])
    if any(p["part"] == "middleware:TodoListMiddleware" for p in header["placements"]):
        assert any(
            e["kind"] == "tool_call" and e["facts"]["tool"] == "write_todos" for e in entries
        )
    transcript = (out / "transcript.md").read_text(encoding="utf-8")
    assert {r["name"] for r in rows} == {d["sdk"] for d in observed}
    for row in rows:
        docs = [d for d in observed if d["sdk"] == row["name"]]
        assert set(row["source_ids"]) == {d["source_id"] for d in docs}
        statuses = {(d["version"], d["status"]) for d in docs}
        has_conflict = len(statuses) > len({d["version"] for d in docs})
        assert row["summary"].startswith("Conflicting release claims.") == has_conflict
        assert all(d["claim"] in row["summary"] and d["source_id"] in transcript for d in docs)
    (out / "selected-source.json").write_text(
        json.dumps(
            {
                "output": {"stage": report["stage"], "name": report["name"]},
                "tool": requested_tool,
                "returned": observed,
                "tool_entry": reader["address"],
                "tool_body_hash": reader["body"]["hash"],
                "locked": locked,
                "external_spend_usd": 0,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return rows


def compare(destination, primary, alternate):
    reports = []
    sources = []
    for run in (primary, alternate):
        out = destination / run
        receipt = json.loads((out / "receipt.json").read_bytes())
        assert receipt["run"]["accepted"] and receipt["run_id"] == run
        (report,) = receipt["outputs"]
        data = (out / report["file"]).read_bytes()
        assert (
            "sha256:" + sha256(data).hexdigest() == report["opened_hash"] == report["recorded_hash"]
        )
        reports.append({r["name"]: r for r in json.loads(data)["sdks"]})
        sources.append(json.loads((out / "selected-source.json").read_bytes())["tool"])
    assert sources[0] != sources[1]
    assert reports[0].keys() == reports[1].keys()
    changed = [
        {"sdk": sdk, "primary": before, "alternate": reports[1][sdk]}
        for sdk, before in reports[0].items()
        if before != reports[1][sdk]
    ]
    assert len(changed) == 1
    diff = changed[0]
    assert diff["primary"]["source_ids"] != diff["alternate"]["source_ids"]
    assert diff["primary"]["summary"] != diff["alternate"]["summary"]
    return {"runs": [primary, alternate], "tools": sources, "changed": changed}


def seed_all(profile=None):
    directory = DATA / "sdk_research"
    paths = sorted((directory / "items").glob("*/*.yaml"))
    paths += sorted((DATA / "sdk_gateway/items").glob("*/*.yaml"))
    owner = profile or read_env()["MC_INSTALLATION"]

    def apply(*args):
        return command(*args, "--profile", owner)

    first = [apply("catalog", "put", path) for path in paths]
    archive = "skill:release-archive@1"
    state = apply("catalog", "show", "--ref", archive)
    if state["state"] != "revoked":
        state = apply("catalog", "revoke", "--ref", archive)
    generation = state["generation"]
    for path, original in zip(paths, first, strict=True):
        repeated = apply("catalog", "put", path)
        assert not repeated["created"] and repeated["generation"] == generation
        assert (repeated["ref"], repeated["hash"]) == (original["ref"], original["hash"])
    assert apply("catalog", "show", "--ref", archive)["state"] == "revoked"
    env = read_env()
    with database(env) as conn:
        (postgres,) = conn.execute("SHOW server_version").fetchone()
    table = Path(env["MC_PROVIDER_TABLE_DIR"])
    return {
        "generation": generation,
        "items": [{key: row[key] for key in ("ref", "hash")} for row in first],
        "versions": {
            "postgres": postgres,
            "database_contract": held_contract_version(env),
            "deepagents": version("deepagents"),
            "mcp": version("mcp"),
            "openai": version("openai"),
            "provider_table_pin": yaml.safe_load(
                (table / "providers/deep_agents.yaml").read_bytes()
            )["pin"],
            "provider_table_files": {
                path.relative_to(table).as_posix(): sha256(path.read_bytes()).hexdigest()
                for path in sorted(table.rglob("*.yaml"))
            },
        },
    }


def seed_access(profile, private_profile, proposal_profile):
    profiles = [profile, private_profile, proposal_profile]
    if len(set(profiles)) != len(profiles):
        raise ValueError("The three fixture roles need distinct installation profiles")
    access = DATA / "sdk_gateway/access"
    files = [
        access / "public-report-shape@1.yaml",
        access / "private-report-shape@1.yaml",
        access / "proposed-release-reader@1.yaml",
    ]
    first = [
        command("catalog", "put", path, "--profile", actor)
        for path, actor in zip(files, profiles, strict=True)
    ]
    generation = first[-1]["generation"]
    entries = []
    for path, actor, saved in zip(files, profiles, first, strict=True):
        repeated = command("catalog", "put", path, "--profile", actor)
        assert not repeated["created"] and repeated["generation"] == generation
        assert repeated["ref"] == saved["ref"] and repeated["hash"] == saved["hash"]
        entries.append({"ref": saved["ref"], "hash": saved["hash"]})
    with database(read_env()) as conn:
        actors = []
        for entry, expected in zip(entries, ("person", "person", "agent"), strict=True):
            publisher, admitted, kind = conn.execute(
                "SELECT c.publisher_id, c.admitted, a.actor_chain->-1->>'kind' "
                "FROM mission_control.catalog_item c JOIN mission_control.audit_row a "
                "ON a.tenant_id=c.tenant_id AND a.inputs->>'ref'=c.ref "
                "WHERE c.ref=%s AND a.outcome='item_put'",
                (entry["ref"],),
            ).fetchone()
            assert kind == expected and admitted == (expected == "person")
            entry.update(publisher=str(publisher), admitted=admitted)
            actors.append(publisher)
        assert actors[0] != actors[1]
    return {"generation": generation, "items": entries}


def serve(stop_file=None):
    if stop_file and stop_file.exists():
        raise ValueError("Choose a new stop file for this fixture process")
    with (
        ThreadingHTTPServer(("127.0.0.1", 8796), Gateway) as gateway,
        sdk_research_walk.sources(ROOT),
    ):
        print("Local MCP sources and SDK gateway ready", flush=True)
        if stop_file is None:
            gateway.serve_forever()
        else:
            gateway.timeout = 0.5
            while not stop_file.exists():
                gateway.handle_request()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    verbs = parser.add_subparsers(dest="verb", required=True)
    verbs.add_parser("serve").add_argument("--stop-file", type=Path)
    verbs.add_parser("seed").add_argument("--profile")
    scope = verbs.add_parser("seed-access")
    scope.add_argument("--profile", required=True)
    scope.add_argument("--private-profile", required=True)
    scope.add_argument("--proposal-profile", required=True)
    send = verbs.add_parser("submit")
    send.add_argument("manifest", type=Path)
    send.add_argument("--profile")
    launch = verbs.add_parser("approve-start")
    launch.add_argument("run")
    launch.add_argument("--profile")
    launch.add_argument(
        "--submission", type=Path, help="Captured successful API or MCP submit reply"
    )
    check = verbs.add_parser("verify")
    check.add_argument("run")
    check.add_argument("--server")
    check.add_argument("--search-server")
    check.add_argument("--profile")
    diff = verbs.add_parser("compare")
    diff.add_argument("primary")
    diff.add_argument("alternate")
    for verb in (send, launch, check, diff):
        verb.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    if args.verb == "serve":
        serve(args.stop_file)
    elif args.verb == "seed-access":
        print(
            json.dumps(
                seed_access(args.profile, args.private_profile, args.proposal_profile), indent=2
            )
        )
    elif args.verb == "seed":
        print(json.dumps(seed_all(args.profile), indent=2))
    elif args.verb == "compare":
        print(json.dumps(compare(args.out, args.primary, args.alternate), indent=2))
    elif args.verb == "submit":
        print(json.dumps(submit(args.manifest, args.out, args.profile), indent=2))
    elif args.verb == "approve-start":
        approve_start(args.run, args.out, args.profile, submission=args.submission)
    else:
        seal = json.loads((args.out / args.run / "submitted.json").read_bytes())
        verify(seal, args.out, args.server, args.search_server, args.profile)


if __name__ == "__main__":
    main()
