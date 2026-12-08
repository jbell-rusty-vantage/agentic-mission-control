"""Recheck the installed 21 decisions and five incompatible mutations through the public API."""

import argparse
import copy
import json
from datetime import UTC, datetime
from pathlib import Path

import yaml
from tools.dev.runs import Client
from tools.fixtures.graph.graph_operator_fixture import CONTRACTS
from tools.fixtures.graph.graph_session import save
from tools.fixtures.graph.graph_session_two import check
from tools.fixtures.graph.provision_catalog_fixture import require

from mission_control.adapters.local.missionctl_profile import read_profile_file


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--register", type=Path, required=True)
    args = parser.parse_args()
    base = args.register.parent
    root = base.parent
    author_profile = json.loads((root / "profiles.json").read_bytes())["author"]["profile_file"]
    client = Client(read_profile_file(Path(author_profile)))
    dest = root / "compile" / datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    rows = []
    try:
        for name in CONTRACTS:
            source = (base / ("operator-" + name) / "installed.yaml").read_bytes()
            reply = check(client, source, dest, name)
            rows.append(
                {
                    "case": name,
                    "passed": reply.get("outcome") == "passed",
                    "refusals": reply.get("refusals", []),
                }
            )
        template = yaml.safe_load((base / "operator-count_support/installed.yaml").read_bytes())
        for name, field, mutation in (
            ("param-type", "params", lambda s: s["params"].update(claim_key=42)),
            ("input-name", "inputs", lambda s: s["inputs"][0].update(name="wrong")),
            ("output-name", "outputs", lambda s: s["outputs"][0].update(name="wrong")),
            ("input-type", "inputs", lambda s: s["inputs"][0].update({"from": "seed.text"})),
            ("output-type", "outputs", lambda s: s["outputs"][0].update(form="text", schema=None)),
        ):
            document = copy.deepcopy(template)
            seed, compute = document["workflow"]["stages"]
            if name == "input-type":
                seed["outputs"].append({"name": "text", "form": "text", "media_type": "text/plain"})
            mutation(compute)
            if name == "output-type":
                del compute["outputs"][0]["schema"]
            reply = check(client, yaml.safe_dump(document, sort_keys=False).encode(), dest, name)
            findings = [f for f in reply.get("refusals", []) if f["code"] == "OPERATOR_INVALID"]
            rows.append(
                {
                    "case": name,
                    "passed": any(f["reason"] == field for f in findings),
                    "refusals": reply.get("refusals", []),
                }
            )
    finally:
        client.http.close()
        save(dest / "register.json", rows)
    require(all(r["passed"] for r in rows), str([r["case"] for r in rows if not r["passed"]]))
    print(dest / "register.json")


if __name__ == "__main__":
    main()
