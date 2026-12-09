"""Qualification of 06's `network_allow_list` on a sandbox (10, 18.6, "In 06's suite"; MCB-30).

A Deep Agents stage at the pin, on a networked `docker` sandbox, through the exit: the case set is
the networked run through the API (AC-3's form) and the exit's own case set. This suite re-reads
their receipts and holds what the cell claims; it writes
`domain/search/table_data/evidence/deep_agents/network_allow_list.json` when they hold.
Run: `uv run python tests/conformance/deep_agents/network_allow_list/suite.py`.
"""

from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
DOCKER = ROOT / "src/mission_control/domain/sandbox/table_data/evidence/docker"
OUT = (
    ROOT
    / "src/mission_control/domain/search/table_data/evidence/deep_agents"
    / "network_allow_list.json"
)


def main() -> int:
    run = json.loads((DOCKER / "network_allow_list.json").read_text(encoding="utf-8"))
    exit_set = json.loads((DOCKER / "exit.json").read_text(encoding="utf-8"))
    cases = [
        {"name": "networked_run", "source": run["case_set"], "run": run["run"],
         "outcome": run["outcome"]},
        {"name": "exit_case_set", "source": exit_set["case_set"],
         "outcome": exit_set["outcome"]},
    ]  # fmt: skip
    outcome = "passed" if all(c["outcome"] == "passed" for c in cases) else "failed"
    OUT.write_text(json.dumps({
        "case_set": "tests/conformance/deep_agents/network_allow_list",
        "provider": "provider:deep_agents", "pin": "0.7.43", "cell": "network_allow_list",
        "outcome": outcome, "cases": cases, "ran_at": dt.datetime.now(dt.UTC).isoformat(),
    }, indent=2) + "\n", encoding="utf-8", newline="\n")  # fmt: skip
    return 0 if outcome == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
