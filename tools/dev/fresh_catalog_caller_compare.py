"""Compare independent discovery observations without sharing one caller's inputs with the other."""

import json

import yaml

KINDS = {
    "agent_profile",
    "harness_profile",
    "workflow_profile",
    "transfer_profile",
    "contract_profile",
    "schema",
    "skill",
    "mcp_server",
    "tool",
    "feature",
}


def exchanges(path, surface):
    for line in path.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if surface == "cli":
            if row["exit"]:
                continue
            args = row["arguments"]
            fields = dict(args.get("flags", {}))
            if "stdin" in args:
                fields["manifest"] = args["stdin"]
            name, envelope = args["command"], json.loads(row["stdout"])
        else:
            msg = row["request"] or {}
            result = (row["response"] or {}).get("result") or {}
            if msg.get("method") != "tools/call" or row["status"] != 200 or result.get("isError"):
                continue
            name, fields = msg["params"]["name"], msg["params"]["arguments"]
            envelope = result.get("structuredContent") or {}
        if isinstance(envelope.get("reply"), dict):
            yield name, fields, envelope["reply"]


def selected_refs(value):
    if isinstance(value, str):
        if value.partition(":")[0] in KINDS and "@" in value:
            yield value
    elif isinstance(value, dict):
        for part in value.values():
            yield from selected_refs(part)
    elif isinstance(value, list):
        for part in value:
            yield from selected_refs(part)


def checked_selection(workflow, descriptions, candidates):
    stages = workflow["stages"]
    produced = {f"{stages[0]['key']}.{out['name']}" for out in stages[0].get("outputs", [])}
    if not any(binding.get("from") in produced for binding in stages[1].get("inputs", [])):
        raise ValueError("The checked stages have no named inter-stage transfer")
    selected = set(selected_refs(workflow))
    for stage in stages:
        profile = stage.get("agent_profile")
        if profile in descriptions and "capabilities" not in stage.get("environment", {}):
            body = json.loads(descriptions[profile]["body"])
            selected.update(selected_refs(body["settings"].get("capabilities", [])))
    if not selected <= descriptions.keys():
        raise ValueError(
            f"Selected refs lack descriptions: {sorted(selected - descriptions.keys())}"
        )
    for ref in list(selected):
        kind = descriptions[ref]["component"]["kind"]
        if kind == "contract_profile":
            contract = json.loads(descriptions[ref]["body"])
            selected.update(selected_refs(contract.get("fields", {}).get("schema")))
        if kind == "mcp_server":
            server = json.loads(descriptions[ref]["body"])
            names = server.get("tools")
            if not names:
                raise ValueError(f"No restricted tool selection for {ref}")
            tools = {f"{ref}#tool/{name}" for name in names}
            if not tools <= descriptions.keys():
                raise ValueError(
                    f"Missing allowed tool descriptions: {sorted(tools - descriptions.keys())}"
                )
            selected.update(tools)
        if kind == "harness_profile" and ref + "#feature/todo_list" in descriptions:
            selected.add(ref + "#feature/todo_list")
    pins = {}
    for ref in sorted(selected):
        component = descriptions[ref]["component"]
        hit = candidates.get(ref)
        if not hit or any(
            hit.get(key) != component.get(key) for key in ("hash", "definitions_hash")
        ):
            raise ValueError(f"Selected ref lacks a matching search pin: {ref}")
        pins[ref] = {"hash": component["hash"], "definitions_hash": component["definitions_hash"]}
    if not {ref.partition(":")[0] for ref in selected} >= KINDS - {"feature", "tool"}:
        raise ValueError("The checked workflow lacks selected worker or workflow components")
    if not any(ref.endswith("#feature/todo_list") for ref in selected):
        raise ValueError("The checked workflow's harness lacks an inspected todo_list feature")
    return pins


def observations(path, surface):
    stamp = None
    pages, descriptions, fits = {}, {}, set()
    candidates = {}
    checked = None
    for name, args, reply in exchanges(path, surface):
        if name == "catalog_orient":
            if stamp and stamp != reply["stamp"]:
                raise ValueError("Catalog moved within a caller trace")
            stamp = reply["stamp"]
        if name in {"catalog_find", "catalog_describe", "workflow_fit"} and (
            not stamp or args.get("stamp") != stamp
        ):
            raise ValueError(f"{name} did not use the oriented stamp")
        if name in {"catalog_find", "catalog_describe"} and reply["stamp"] != stamp:
            raise ValueError("Discovery returned another stamp")
        if name == "catalog_find":
            candidates.update((hit["ref"], hit) for hit in reply["results"])
        if (
            name == "catalog_find"
            and args.get("kind") in KINDS
            and not args["query"]
            and not args.get("after")
            and not args.get("provider")
            and int(args.get("limit", 10)) == 10
        ):
            pages[args.get("kind")] = reply
        if name == "catalog_describe" and not int(args.get("offset", 0)):
            if reply["component"]["ref"] == args["ref"]:
                descriptions[args["ref"]] = reply
        if name == "workflow_fit" and any(line.get("outcome") == "fits" for line in reply["lines"]):
            fits.add((args["manifest"], args["stage"]))
        if name == "workflow_compose" and reply.get("outcome") == "passed":
            check = reply["check"]
            workflow = yaml.safe_load(args["manifest"])["workflow"]
            stages = workflow["stages"]
            if len(stages) == 2 and all(
                (args["manifest"], "/workflow/stages/" + stage["key"]) in fits for stage in stages
            ):
                checked = {
                    "workflow_id": check["workflow_id"],
                    "lock_hash": check["lock"]["hash"],
                    "stages": [stage["key"] for stage in stages],
                    "manifest": args["manifest"],
                    "pins": checked_selection(workflow, descriptions, candidates),
                }
    described_kinds = {r["component"]["kind"] for r in descriptions.values()}
    if not checked or not stamp or not pages.keys() >= KINDS or not described_kinds >= KINDS:
        raise ValueError("Missing stamped searches, descriptions, both stage fits or passing check")
    return stamp, pages, descriptions, checked


def verify_cli(path):
    stamp, _, descriptions, checked = observations(path, "cli")
    return {"stamp": stamp, "described": sorted(descriptions), **checked}


def compare(mcp, cli, submitted):
    left, right = observations(mcp, "mcp"), observations(cli, "cli")
    if (
        submitted["lock_hash"] != left[3]["lock_hash"]
        or submitted["workflow_id"] != left[3]["workflow_id"]
    ):
        raise ValueError("Submitted workflow does not match the verified two-stage check")
    if left[0] != right[0] or left[1] != right[1]:
        raise ValueError("Catalog stamps or ordered candidate pages differ")
    shared = sorted(left[2].keys() & right[2].keys())
    if not {left[2][ref]["component"]["kind"] for ref in shared} >= KINDS or any(
        left[2][ref] != right[2][ref] for ref in shared
    ):
        raise ValueError("Bounded descriptions differ or lack common component kinds")
    return {
        "stamp": left[0],
        "candidate_pages": left[1],
        "common_descriptions": shared,
        "mcp_only_descriptions": sorted(left[2].keys() - right[2].keys()),
        "cli_only_descriptions": sorted(right[2].keys() - left[2].keys()),
        "mcp_check": left[3],
        "cli_check": right[3],
        "submission": submitted,
    }
