"""Exercise a script's time ceiling and committed identity replay on the compute worker."""

import argparse
import json
import os
import threading
from datetime import UTC, datetime
from http.server import ThreadingHTTPServer
from pathlib import Path
from uuid import uuid4

from tools.fixtures.graph.graph_operator_fixture import OWNER, PORT, OperatorGateway, run
from tools.fixtures.graph.graph_session import save
from tools.fixtures.graph.graph_session_two import documents
from tools.fixtures.graph.provision_catalog_fixture import OPS, Fixture, require

from mission_control.domain.catalog.operator_item import operator_item
from mission_control.domain.engine.canonical_json import hash_canonical


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    f = Fixture(OWNER, None, {}, "s2-vm-" + uuid4().hex[:8] + "-")
    ref = "operator:script-timeout@1"
    family = ref.split("@", maxsplit=1)[0]
    pub = f.mint("publisher", "publisher", "publisher", [], [family])
    auth = f.mint(
        "author",
        "agent",
        "author",
        OPS,
        [
            family,
            "operator:script",
            "model:operator-carrier",
            "provider:deep_agents",
            "schema:finding",
            "transfer_profile:standard",
        ],
    )
    save(args.out / "profiles.json", {"publisher": pub, "author": auth})
    body = operator_item("script")["body"]
    program = [{"op": "jump", "address": 0}]
    body["script"] = {
        "entrypoint": "projection-v1",
        "program": program,
        "executable_hash": hash_canonical(program),
        "max_steps": 65536,
    }
    body["limits"] = {**body["limits"], "time_ms": 10}
    pins = [
        f.call("publisher", "catalog_put", {"document": json.dumps({"ref": ref, "body": body})})
        for _ in range(2)
    ]
    require(pins[0]["hash"] == pins[1]["hash"], "Script pin moved")
    save(args.out / "seed.json", pins)
    docs = documents(Path(os.environ["DEV_SPECS_DIR"]) / "issues/notes/graph-sessions")
    source = docs["operator-script"]
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    installed = source.replace(b"operator:script@1", ref.encode()).replace(
        b"      kind: operator", b"      on_reject: fail\n      kind: operator"
    )
    with ThreadingHTTPServer(("127.0.0.1", PORT), OperatorGateway) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            timeout = run(
                args,
                docs,
                "script",
                stamp,
                arm="timeout",
                replacement=installed,
                refusal="execution timed out",
            )
            replay = run(args, docs, "script", stamp, arm="recorded-replay")
        finally:
            server.shutdown()
    save(args.out / stamp / "register.json", [timeout, replay])
    require(timeout["status"] == replay["status"] == "passed", "Script arm incomplete")
    receipt = json.loads(Path(replay["receipt"]).read_bytes())
    require(
        receipt["results"]["rows"]["revision"]["stated"]["cache"] == "committed",
        "Identity script was rerun",
    )
    print(args.out / stamp / "register.json")


if __name__ == "__main__":
    main()
