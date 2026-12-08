"""Check every evidence export and regenerate a compact, independent operator report."""

import argparse
import json
from pathlib import Path

from tools.dev.runs import check_evidence
from tools.fixtures.graph.graph_session import save
from tools.fixtures.graph.provision_catalog_fixture import require

from mission_control.domain.engine.operator_contracts import CONTRACTS


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--register", type=Path, required=True)
    args = parser.parse_args()
    root = args.register.parent
    runs = json.loads(args.register.read_bytes())
    require(
        {row["case"].removeprefix("operator-") for row in runs} == set(CONTRACTS),
        "Expected all 21 carriers",
    )
    rows = []
    for case in sorted(runs, key=lambda row: row["case"]):
        folder = root / case["case"]
        require(case["status"] == "passed", "A carrier has no passing receipt")
        observation = json.loads((folder / "receipt.json").read_bytes())
        execution = folder / observation["run"] / "execution"
        require(not check_evidence(execution), "Export digest check failed")
        record = json.loads((execution / "receipt.json").read_bytes())
        check = json.loads((folder / "installed.json").read_bytes())
        source = json.loads((folder / "source.json").read_bytes())
        revisions = {name: row["revision"] for name, row in observation["results"].items()}
        for value in observation["results"].values():
            require(value["actual"] == value["expected"], "Observed row mismatch")
        rows.append(
            {
                "carrier": case["case"],
                "status": "passed",
                "run": observation["run"],
                "address": "compute",
                "attempt": observation["compute"]["attempt"],
                "source_sha256": source["sha256"],
                "installed_sha256": check["sha256"],
                "lock": check["reply"]["lock"]["hash"],
                "revision_ids": {k: r["revision_id"] for k, r in revisions.items()},
                "acceptance_positions": {k: r["acceptance_position"] for k, r in revisions.items()},
                "compute_session_started": observation["compute"]["session_started_at"],
                "compute_first_model_call": observation["compute"]["first_model_call_at"],
                "usage": record["usage"],
                "priced_receipt": record["priced_receipt"],
                "api_receipt": str((folder / "receipt.json").relative_to(root)),
                "export": str(execution.relative_to(root)),
            }
        )
    save(
        root / "verified.json",
        {
            "checkpoint": "2.2",
            "issue": "MCB-101",
            "carriers": len(rows),
            "reported_input_tokens": sum(r["usage"]["input_tokens"] for r in rows),
            "reported_output_tokens": sum(r["usage"]["output_tokens"] for r in rows),
            "seed_agent_calls": sum(r["usage"]["model_calls"] for r in rows),
            "external_spend_usd": 0,
            "basis": (
                "Local scripted model on loopback 18923. "
                "Every token count came from the recorded usage of each run."
            ),
            "rows": rows,
        },
    )


if __name__ == "__main__":
    main()
