"""Replay independent caller observations on a corrected catalog without submitting a run."""

import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

from fresh_catalog_caller import rpc, verify, witness, write_json
from fresh_catalog_caller_cli import execute
from fresh_catalog_caller_compare import compare, observations


def discovery_requests(path, surface):
    """Keep even unsuccessful old discovery probes. Some unselected refs can lose eligibility."""
    for line in path.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if surface == "mcp":
            msg = row["request"] or {}
            if msg.get("method") != "tools/call":
                continue
            name, fields = msg["params"]["name"], msg["params"]["arguments"]
        else:
            args = row["arguments"]
            name, fields = args["command"], args.get("flags", {})
        if name in {"catalog_find", "catalog_describe"}:
            yield name, fields


def replay(request, path, surface, original, private_ref, shared_title):
    orient = request("catalog_orient", {})
    stamp = orient["reply"]["stamp"]
    removed = []
    for name, fields in discovery_requests(path, surface):
        if fields.get("after"):
            raise ValueError("A paginated replay needs the new preceding page cursor")
        reply = request(name, {**fields, "stamp": stamp})
        if not reply.get("reply"):
            codes = [row["code"] for row in reply.get("refusals", [])]
            if (
                name != "catalog_describe"
                or fields["ref"] in original["pins"]
                or codes != ["ITEM_NOT_FOUND"]
            ):
                raise ValueError(f"Unexpected replay refusal for {name}: {codes}")
            removed.append(fields["ref"])
    sibling = request(
        "catalog_find",
        {"kind": private_ref.partition(":")[0], "query": shared_title, "stamp": stamp, "limit": 10},
    )["reply"]
    if (
        sibling["stamp"] != stamp
        or sibling["total"] != len(sibling["results"])
        or not any(hit["basis"] == "exact title" for hit in sibling["results"])
    ):
        raise ValueError("Incomplete private-sibling search")
    if any(row["ref"] == private_ref for row in sibling["results"]):
        raise ValueError("Private sibling exposed")
    hidden = request("catalog_describe", {"ref": private_ref, "stamp": stamp})
    if [r["code"] for r in hidden.get("refusals", [])] != ["ITEM_NOT_FOUND"]:
        raise ValueError("Private sibling description exposed")
    manifest = original["manifest"]
    for stage in original["stages"]:
        reply = request(
            "workflow_fit",
            {"manifest": manifest, "stage": "/workflow/stages/" + stage, "stamp": stamp},
        )
        if not any(
            line["outcome"] == "fits" for line in (reply.get("reply") or {}).get("lines", [])
        ):
            raise ValueError(f"Replayed stage no longer fits: {stage}")
    reply = request("workflow_compose", {"manifest": manifest})
    composed = reply.get("reply") or {}
    checked = composed.get("check") or {}
    if composed.get("outcome") != "passed" or checked["lock"]["hash"] != original["lock_hash"]:
        raise ValueError("The original checked manifest did not reproduce its lock")
    return {
        "removed": sorted(set(removed)),
        "sibling_search": sibling,
        "private_describe_refusal": "ITEM_NOT_FOUND",
    }


def replay_cli(profile, executable, path, out, original, private_ref, shared_title):
    with tempfile.TemporaryDirectory(prefix="mc-revalidate-cli-") as temp:
        home = Path(temp)
        (home / ".missionctl").mkdir()
        shutil.copyfile(profile, home / ".missionctl/caller.json")
        token = json.loads(profile.read_bytes())["token"]

        def request(name, fields):
            args = {"command": name, "flags": {k: v for k, v in fields.items() if k != "manifest"}}
            if "manifest" in fields:
                args["stdin"] = fields["manifest"]
            run = execute(executable, home, args)
            record = json.dumps({"arguments": args, **run}).replace(token, "[redacted]")
            with out.open("a", encoding="utf-8") as dest:
                dest.write(record + "\n")
            return json.loads(run["stdout"])

        return replay(request, path, "cli", original, private_ref, shared_title)


def replay_mcp(profile, path, out, original, private_ref, shared_title):
    auth = json.loads(profile.read_bytes())
    token = auth["token"]
    with witness(urlsplit(auth["server"]), token, out) as observer:
        worker = threading.Thread(target=observer.serve_forever, daemon=True)
        worker.start()
        url = f"http://127.0.0.1:{observer.server_port}/mcp"
        try:
            rpc(
                url,
                token,
                "initialize",
                {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "catalog-revalidation", "version": "1"},
                },
            )
            rpc(url, token, "tools/list", {})

            def request(name, fields):
                result = rpc(url, token, "tools/call", {"name": name, "arguments": fields})
                return result.get("structuredContent") or json.loads(result["content"][0]["text"])

            return replay(request, path, "mcp", original, private_ref, shared_title)
        finally:
            observer.shutdown()
            worker.join()


def corrected_inventory(pages, descriptions):
    for kind in ("feature", "tool", "mcp_server"):
        refs = [hit["ref"] for hit in pages[kind]["results"]]
        if len(set(refs)) != len(refs) or pages[kind]["total"] != len(refs):
            raise ValueError(f"Incomplete or duplicated {kind} inventory")
    allowed = set()
    for row in pages["mcp_server"]["results"]:
        ref = row["ref"]
        server = json.loads(descriptions[ref]["body"])
        allowed.update(f"{ref}#tool/{name}" for name in server["tools"])
    if allowed != {row["ref"] for row in pages["tool"]["results"]}:
        raise ValueError("Projected tools disagree with the visible servers' admitted allowlists")
    return {
        "allowed_tools": sorted(allowed),
        "unique_features": [r["ref"] for r in pages["feature"]["results"]],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("profile", "mcp", "cli", "out"):
        parser.add_argument("--" + option, required=True, type=Path)
    parser.add_argument(
        "--missionctl",
        type=Path,
        default=Path(sys.executable).with_name(
            "missionctl.exe" if os.name == "nt" else "missionctl"
        ),
    )
    parser.add_argument("--private-ref", required=True)
    parser.add_argument("--shared-title", required=True)
    args = parser.parse_args()
    if json.loads(args.profile.read_bytes())["kind"] != "agent":
        raise ValueError("Replay requires the same scoped agent profile")
    original = compare(args.mcp, args.cli, verify(args.mcp))
    args.out.mkdir(parents=True, exist_ok=False)
    mcp = args.out / "coordinator-mcp.jsonl"
    cli = args.out / "missionctl.jsonl"
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(
            replay_mcp,
            args.profile,
            args.mcp,
            mcp,
            original["mcp_check"],
            args.private_ref,
            args.shared_title,
        )
        second = pool.submit(
            replay_cli,
            args.profile,
            args.missionctl.resolve(),
            args.cli,
            cli,
            original["cli_check"],
            args.private_ref,
            args.shared_title,
        )
        removed = {"mcp": first.result(), "cli": second.result()}
    if removed["mcp"]["sibling_search"] != removed["cli"]["sibling_search"]:
        raise ValueError("Private-sibling search differed across surfaces")
    left, right = observations(mcp, "mcp"), observations(cli, "cli")
    if left[0] != right[0] or left[1] != right[1]:
        raise ValueError("Replayed surfaces disagree on stamp or ordered candidates")
    common = sorted(set(left[2]) & set(right[2]))
    if any(left[2][ref] != right[2][ref] for ref in common):
        raise ValueError("Replayed bounded descriptions differ")
    for key, observed in (("mcp_check", left), ("cli_check", right)):
        if observed[3]["pins"] != original[key]["pins"]:
            raise ValueError(f"Selected pins changed for {key}")
    evidence = {
        "method": "operator replay of original independent caller observations",
        "source_trace_sha256": {
            p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (args.mcp, args.cli)
        },
        "original_stamp": original["stamp"],
        "stamp": left[0],
        "visibility": removed,
        "original_submission": original["submission"],
        "candidate_pages": left[1],
        "common_descriptions": common,
        "mcp_check": left[3],
        "cli_check": right[3],
        **corrected_inventory(left[1], left[2]),
    }
    write_json(args.out / "revalidation.json", evidence)
    print(f"Revalidated {len(common)} bounded descriptions at {left[0]}")


if __name__ == "__main__":
    main()
