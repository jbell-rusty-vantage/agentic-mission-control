"""Drive absent evidence, stable ties, conflicts and same-input races through the compute worker."""

import argparse
import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from http.server import ThreadingHTTPServer
from pathlib import Path
from uuid import uuid4

import yaml
from tools.fixtures.graph.graph_operator_fixture import PORT, OperatorGateway, run
from tools.fixtures.graph.graph_session import save
from tools.fixtures.graph.graph_session_two import documents
from tools.fixtures.graph.provision_catalog_fixture import require


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    docs = documents(Path(os.environ["DEV_SPECS_DIR"]) / "issues/notes/graph-sessions")
    stamp = "arms-" + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    claim = "X-" + uuid4().hex[:8]
    a = {"id": "a", "claim": claim, "position": "supports", "evidence_ids": ["E1", "E1", "E2"]}
    b = {"id": "b", "claim": claim, "position": "supports", "evidence_ids": ["E1"]}
    c = {"id": "c", "claim": claim, "position": "disputes", "evidence_ids": ["E3"]}
    rows = [b, c, a]
    result = {
        "claims": [
            {"claim": claim, "position": "disputes", "evidence_ids": ["E3"], "support": 1},
            {"claim": claim, "position": "supports", "evidence_ids": ["E1", "E2"], "support": 2},
        ]
    }
    cases = [
        ("count_support", "race-a", rows, {}, result, None),
        ("count_support", "race-b", rows, {}, result, None),
        ("count_support", "empty", [], {}, {"claims": []}, None),
        ("sort", "stable", rows, {}, {"rows": rows}, None),
        (
            "dedupe",
            "disputed-key",
            [a, a, {**c, "id": "a"}],
            {},
            {"rows": [a, {**c, "id": "a"}]},
            None,
        ),
        ("count_support", "malformed", rows, {"evidence_key": "/absent"}, None, "missing field"),
        ("validate", "as-rows", rows, {}, {"valid": rows}, None),
        ("validate", "as-value", rows, {}, {"valid": []}, None),
    ]

    def arm(entry):
        op, arm_name, source, params, expected, refusal = entry
        manifest = yaml.safe_load(docs["operator-" + op])
        seed, stage = manifest["workflow"]["stages"]
        seed["instruction"] = "Submit these named values. rows = " + json.dumps(
            source, separators=(",", ":")
        )
        stage["params"].update(params)
        if arm_name == "as-value":
            stage["inputs"][0]["name"] = "value"
        if refusal:
            stage["on_reject"] = "fail"
        return run(
            args,
            docs,
            op,
            stamp,
            arm=arm_name,
            replacement=yaml.safe_dump(manifest, sort_keys=False).encode(),
            expected_rows=expected,
            refusal=refusal,
        )

    with ThreadingHTTPServer(("127.0.0.1", PORT), OperatorGateway) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with ThreadPoolExecutor(max_workers=3) as pool:
                seen = []
                for row in pool.map(arm, cases):
                    print(row, flush=True)
                    seen.append(row)
                    save(args.out / stamp / "register.json", seen)
        finally:
            server.shutdown()
    a, b = [json.loads(Path(row["receipt"]).read_bytes()) for row in seen[:2]]
    revisions = [row["results"]["claims"]["revision"] for row in (a, b)]
    claims = [v["stated"] for v in revisions]
    require(
        {s["cache"] for s in claims} == {"committed", "claimed"}
        and len({s["cache_key"] for s in claims}) == len({s["result_hash"] for s in claims}) == 1
        and len({r["revision_id"] for r in revisions}) == 2,
        "Race did not reuse the first committed value",
    )
    save(
        args.out / stamp / "cache-race.json", {"runs": [a["run"], b["run"]], "revisions": revisions}
    )
    require(all(r["status"] == "passed" for r in seen), "Incomplete additional carriers")
    meanings = [
        json.loads(Path(row["receipt"]).read_bytes())["results"]["valid"]["revision"]["stated"]
        for row in seen[-2:]
    ]
    require(len({m["cache_key"] for m in meanings}) == 2, "Optional named inputs collide")
    save(args.out / stamp / "named-input-cache.json", meanings)


if __name__ == "__main__":
    main()
