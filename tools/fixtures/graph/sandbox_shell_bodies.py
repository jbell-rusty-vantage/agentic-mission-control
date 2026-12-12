"""Read back a run's `shell` entries, open and close bodies, through the API (10, 7.11).

    PYTHONPATH=. python tools/fixtures/graph/sandbox_shell_bodies.py RUN_ID [--profile P]

Reads only: `run_entries` and `run_entry` with the caller's profile. Prints one JSON object per
command: the sandbox, the command, its exit code and the output the session received.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools" / "dev"))

from runs import open_client, pages, read_body


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("run_id")
    parser.add_argument("--profile")
    args = parser.parse_args()
    client = open_client(args.profile)
    for row in pages(client.read, args.run_id, "run_entries", "entries", limit=100, budget=32000):
        if row["kind"] != "shell":
            continue
        body = json.loads(read_body(client, args.run_id, row["address"]))
        print(
            json.dumps(
                {
                    "address": row["address"],
                    "sandbox": row["facts"].get("sandbox"),
                    "exit_code": row["facts"].get("exit_code"),
                    "command": body["command"],
                    "output": body["output"],
                }
            )
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
