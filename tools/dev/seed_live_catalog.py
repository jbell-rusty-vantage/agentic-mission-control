"""Publish the live release-research catalog and verify immutable refs in a new process."""

import argparse
import asyncio
import json
import subprocess
import sys
from pathlib import Path

from mission_control.adapters.local.missionctl_profile import read_profile_file
from mission_control.application.edge.request_parse import mint_request_id
from mission_control.domain.catalog.catalog_items import read_item_file
from mission_control.interfaces.cli.missionctl import load_snapshot
from mission_control.interfaces.cli.missionctl_client import call_server

ITEMS = Path(__file__).resolve().parents[2] / "deployments/live-research/items"
INVENTORY = (
    Path(__file__).resolve().parents[2]
    / "evidence/proofs/coordinator-catalog/live-vendor-inventory.json"
)


async def run(args):
    profile = read_profile_file(args.profile)
    if profile.kind not in ("publisher", "owner"):
        raise ValueError("An admitted publication requires a publisher or owner profile")
    snapshot = load_snapshot()
    inventory = json.loads(args.vendor_inventory.read_bytes())
    rows = []
    documents = sorted(
        ITEMS.glob("*/*.yaml"), key=lambda path: (path.parent.name != "mcp_server", path)
    )
    if not documents:
        raise RuntimeError("Missing live-research catalog documents")
    for path in documents:
        document = path.read_bytes()
        item = read_item_file(document, path=path.relative_to(ITEMS).as_posix())
        name = "catalog_show" if args.readback else "catalog_put"
        result = await call_server(
            snapshot,
            name,
            profile,
            profile.server,
            {"ref": item.ref} if args.readback else {},
            None if args.readback else document,
            mint_request_id(),
        )
        if result.refusals:
            errors = [
                {"code": refusal.code, "reason": refusal.reason} for refusal in result.refusals
            ]
            status = (
                "conflict" if any(e["code"] == "ITEM_VERSION_EXISTS" for e in errors) else "refused"
            )
            rows.append({"ref": item.ref, "status": status, "refusals": errors})
            break
        reply = result.reply
        if reply["ref"] != item.ref or reply["hash"] != item.hash:
            raise RuntimeError(f"Identity or immutable content mismatch for {item.ref}")
        row = {"ref": item.ref, "hash": item.hash, "generation": reply["generation"]}
        if args.readback:
            if not reply["admitted"] or not reply["runnable"] or reply["state"] != "active":
                raise RuntimeError(f"{item.ref} is not active, admitted and runnable")
            row["status"] = "admitted"
            if item.kind == "mcp_server":
                observed = inventory[item.item]
                if (
                    reply["definitions_hash"] != observed["definitions_hash"]
                    or observed["url"] != item.body["url"]
                    or item.body["tools"] != [observed["tool"]]
                ):
                    rows.append(
                        {
                            **row,
                            "status": "vendor_definition_drift",
                            "stored": reply["definitions_hash"],
                            "observed": observed["definitions_hash"],
                        }
                    )
                    break
                if not reply["definitions_hash"] or not set(item.body["tools"]) <= set(
                    reply["tools"]
                ):
                    raise RuntimeError(f"Missing admitted vendor definitions for {item.ref}")
                row["definitions_hash"] = reply["definitions_hash"]
                row["allowed_tools"] = item.body["tools"]
        else:
            row["status"] = "created" if reply["created"] else "reused"
        rows.append(row)
    return {"api": profile.server, "profile": args.profile.stem, "items": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--profile", required=True, type=Path, help="missionctl publisher or owner profile file"
    )
    parser.add_argument(
        "--readback", action="store_true", help="verify previously admitted catalog refs"
    )
    parser.add_argument(
        "--vendor-inventory",
        type=Path,
        default=INVENTORY,
        help="Authenticated metadata-only probe receipt for pin comparison",
    )
    args = parser.parse_args()
    report = asyncio.run(run(args))
    ok = all(row["status"] in ("created", "reused", "admitted") for row in report["items"])
    if ok and not args.readback:
        child = subprocess.run(
            [
                sys.executable,
                __file__,
                "--profile",
                str(args.profile),
                "--readback",
                "--vendor-inventory",
                str(args.vendor_inventory),
            ],
            stdout=subprocess.PIPE,
            text=True,
            check=False,
        )
        ok = child.returncode == 0
        report["readback"] = json.loads(child.stdout) if child.stdout else {"verified": False}
    print(json.dumps(report, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
