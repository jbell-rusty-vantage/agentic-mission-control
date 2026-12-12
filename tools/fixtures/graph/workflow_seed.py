"""The workflow seed (2026-12-09): one published workflow for each stage-graph family of the atlas,
built from the component seed, Mission Control's built-in operators and the seed's own schemas.

    items    put the seed's schemas and every built-in operator as the owner (`catalog_put`)
    check    compile each manifest against the catalog (`workflow_compose`) and print its findings
    publish  check, submit and approve each manifest as the owner, then `workflow_publish` it at
             the index's `version` with its manifest, description and examples, and retire its
             earlier versions. Nothing is started, so nothing is paid.

Every call goes through the API with the owner's missionctl profile. Run from the repository root
with the root on the import path (tools/fixtures/graph/README.md), e.g.
`python -m tools.fixtures.graph.workflow_seed publish --out evidence/seed/<receipt>.json`.
"""

import argparse
import json
import sys
import tomllib
from pathlib import Path
from typing import Any
from uuid import uuid4

from tools.dev.runs import Client, NotReady, Refused, open_client

from mission_control.domain.catalog.operator_item import operator_item
from mission_control.domain.engine.operator_contracts import CONTRACTS

ROOT = Path(__file__).resolve().parents[3]
SEED = ROOT / "deployments" / "workflow-seed"
INDEX = SEED / "workflows.toml"
NL = chr(10)


def put_item(client: Client, document: bytes) -> dict[str, Any]:
    """`catalog_put` takes the item file as its multipart part `document` (08, 5.2)."""
    parts = {"document": ("item.yaml", document), "request": (None, "{}", "application/json")}
    response = client.http.post(
        "/v1/acts/catalog_put", files=parts, headers={"MC-Request-Id": uuid4().hex}
    )
    envelope = response.json()
    if envelope.get("reply") is None:
        raise Refused(f"catalog_put refused: {json.dumps(envelope.get('refusals'))[:600]}")
    reply: dict[str, Any] = envelope["reply"]
    return reply


def put_items(client: Client) -> list[dict[str, Any]]:
    rows = []
    for path in sorted((SEED / "items").glob("*/*.yaml")):
        reply = put_item(client, path.read_bytes())
        rows.append({"ref": reply["ref"], "hash": reply["hash"], "created": reply["created"]})
    for name in sorted(CONTRACTS):
        reply = put_item(client, json.dumps(operator_item(name), sort_keys=True).encode())
        rows.append({"ref": reply["ref"], "hash": reply["hash"], "created": reply["created"]})
    return rows


def workflows() -> list[dict[str, Any]]:
    """Each workflow's index row, with the seed's `version` it is published at."""
    index = tomllib.loads(INDEX.read_text(encoding="utf-8"))
    return [{"version": index["version"], **row} for row in index["workflow"]]


def retire_earlier(client: Client, key: str, version: int) -> list[str]:
    """Retire the workflow's earlier versions that are still active (items are immutable)."""
    retired = []
    for earlier in range(1, version):
        ref = f"workflow:{key}@{earlier}"
        try:
            shown = client.call("catalog_show", {"ref": ref})
        except Refused:
            continue
        if shown["state"] == "active":
            client.call("catalog_retire", {"ref": ref})
            retired.append(ref)
    return retired


def compose(client: Client, document: bytes) -> dict[str, Any]:
    """A manifest's check: `workflow_compose`'s `check`; when validate refused and `check` is
    null, the compose outcome with validate's refusals."""
    composed = client.call("workflow_compose", {}, document)
    if composed["check"] is None:
        return {"outcome": composed["outcome"], "refusals": composed["validate"]["refusals"]}
    checked: dict[str, Any] = composed["check"]
    return checked


def check_one(client: Client, entry: dict[str, Any]) -> dict[str, Any]:
    document = (SEED / "workflows" / entry["file"]).read_bytes()
    checked = compose(client, document)
    if "lock" not in checked:
        return {"file": entry["file"], **checked}
    return {
        "file": entry["file"],
        "outcome": checked["outcome"],
        "counts": checked["counts"],
        "refusals": checked["refusals"],
        "open_items": checked["open_items"],
        "warnings": [w["code"] for w in checked["warnings"]],
        "lock": checked["lock"],
        "workflow_id": checked["workflow_id"],
    }


def publish_one(client: Client, entry: dict[str, Any]) -> dict[str, Any]:
    path = SEED / "workflows" / entry["file"]
    document = path.read_bytes()
    checked = compose(client, document)
    if checked["outcome"] != "passed":
        return {
            "file": entry["file"],
            "outcome": checked["outcome"],
            "refusals": checked["refusals"],
        }
    key = document.decode("utf-8").split("\n  key: ", 1)[1].split("\n", 1)[0].strip()
    seal = client.call(
        "launch_submit",
        {
            "workflow_id": checked["workflow_id"],
            "lock_hash": checked["lock"]["hash"],
            "inputs": entry["examples"][0]["inputs"],
        },
        document,
    )
    plan = client.call("launch_plan", {"run_id": seal["run_id"]})
    answered = client.call(
        "launch_approve",
        {k: seal[k] for k in ("approval_id", "configuration_hash", "plan_hash")}
        | {"renderer_version": plan["renderer_version"], "answer": "yes"},
    )
    published = client.call(
        "workflow_publish",
        {
            "ref": f"workflow:{key}@{entry['version']}",
            "run_id": seal["run_id"],
            "configuration_hash": seal["configuration_hash"],
            "description": entry["description"],
            "examples": entry["examples"],
            "manifest": document.decode("utf-8"),
        },
    )
    return {
        "file": entry["file"],
        "outcome": "published",
        "ref": published["ref"],
        "hash": published["hash"],
        "created": published["created"],
        "run_id": seal["run_id"],
        "approval": answered["state"],
        "lock_hash": checked["lock"]["hash"],
        "warnings": [w["code"] for w in checked["warnings"]],
        "retired": retire_earlier(client, key, entry["version"]),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("items", "check", "publish"))
    parser.add_argument("--only", action="append", help="a manifest file name; repeatable")
    parser.add_argument("--profile")
    parser.add_argument("--out", type=Path, help="write the receipt here as well")
    args = parser.parse_args()
    try:
        client = open_client(args.profile)
        chosen = [w for w in workflows() if not args.only or w["file"] in args.only]
        if args.command == "items":
            result: Any = {"items": put_items(client)}
        elif args.command == "check":
            result = {"checks": [check_one(client, w) for w in chosen]}
        else:
            result = {"api": client.profile.server, "workflows": []}
            for entry in chosen:
                row = publish_one(client, entry)
                result["workflows"].append(row)
                print(json.dumps({k: row.get(k) for k in ("file", "outcome", "ref")}), flush=True)
    except (Refused, NotReady) as error:
        print(str(error), file=sys.stderr)
        return 1
    text = json.dumps(result, indent=2, ensure_ascii=False) + NL
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8", newline=NL)
    print(
        text if args.command != "publish" else json.dumps({"published": len(result["workflows"])})
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
