"""A walk's receipt: the run it drove and the record it read back, for `./dev accept`'s report.

`./dev accept` names a file in `DEV_ACCEPT_RECEIPTS` while it walks. `note` appends one line to it
for the test that is running; `./dev accept` attaches the lines to that test's criterion as `runs`.
The gate of step 3 reads them for its named set (MCB-37, FV-D251: "Capture the concrete API run IDs
and record reads for each criterion in the gate evidence"). Outside `./dev accept` it does nothing.
"""

from __future__ import annotations

import json
import os
from pathlib import Path


def note(run: str, *reads: str) -> None:
    """Record that the running test drove `run` (a run id, or a check's id for a walk that only
    checks) and read back `reads` (each a short description of a read: an operation and its key)."""
    target = os.environ.get("DEV_ACCEPT_RECEIPTS")
    test = os.environ.get("PYTEST_CURRENT_TEST", "").split("::")[-1].split(" ")[0].partition("[")[0]
    if not target or not test:
        return
    line = {"test": test, "run": str(run), "reads": [str(r) for r in reads]}
    with Path(target).open("a", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(line) + "\n")
