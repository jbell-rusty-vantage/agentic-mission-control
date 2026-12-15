"""Observe current run and unit status on the retained API.

Only run_show and run_units are called. Each JSONL line is a local observation,
never a journal event. Transitions between polls can be missed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, get_args
from uuid import UUID, uuid4

import httpx

from mission_control.adapters.local.missionctl_profile import ProfileRefused, read_profile_file
from mission_control.domain.engine.scheduler.state import (
    RunResult,
    RunStatus,
    UnitStatus,
    WaitReason,
)

# Poll slowly enough for an unattended terminal and use the ordinary server page size.
POLL_SECONDS = 5
PAGE_SIZE = 100
# These are JSON replies from the two read operations.
Row = dict[str, Any]


class ObservationError(Exception):
    """A read or log failed validation. Do not append a partial view."""


def read(
    client: httpx.Client, operation: Literal["run_show", "run_units"], run_id: str, **fields: object
) -> Row:
    """Require a successful read of the selected run and omit refusal details."""
    response = client.post(
        f"/v1/reads/{operation}",
        json={"run_id": run_id, **fields},
        headers={"MC-Request-Id": uuid4().hex},
    )
    if response.status_code != 200:
        raise ObservationError(
            f"{operation} unavailable (HTTP {response.status_code}). Check the profile and grant."
        )
    reply = response.json()["reply"]
    if reply["run_id"] != run_id:
        raise ObservationError("Unexpected run in response.")
    return reply


def unit_status(unit: Row) -> Row:
    """Keep only the address, attempt, status, held flag and enumerated wait reason."""
    if (
        not isinstance(unit["address"], str)
        or not unit["address"]
        or not unit["address"].isprintable()
        or unit["status"] not in get_args(UnitStatus)
        or type(unit["attempt"]) is not int
        or unit["attempt"] < 0
        or type(unit["held"]) is not bool
        or unit.get("wait_reason") not in (None, *get_args(WaitReason))
    ):
        raise ObservationError("Unexpected unit metadata.")
    return {key: unit.get(key) for key in ("address", "attempt", "status", "held", "wait_reason")}


def observe(client: httpx.Client, run_id: str) -> Row | None:
    """Collect all units in address order. Skip a poll if the counts changed."""
    overview = read(client, "run_show", run_id)
    if (
        overview["status"] not in get_args(RunStatus)
        or overview.get("result") not in (None, *get_args(RunResult))
        or (overview.get("accepted") is not None and type(overview["accepted"]) is not bool)
    ):
        raise ObservationError("Invalid overview.")
    units: list[Row] = []
    fields: Row = {"limit": PAGE_SIZE}
    while True:
        result = read(client, "run_units", run_id, **fields)
        page = result["page"]
        if page["returned"] != len(result["units"]) or type(page["more"]) is not bool:
            raise ObservationError("Incomplete unit page.")
        for raw in result["units"]:
            unit = unit_status(raw)
            if units and unit["address"] <= units[-1]["address"]:
                raise ObservationError("Duplicate or unordered unit page.")
            units.append(unit)
        if not page["more"]:
            break
        if not result["units"] or page["next"] != units[-1]["address"]:
            raise ObservationError("Missing or inconsistent unit continuation.")
        fields["after"] = page["next"]
    if Counter(unit["status"] for unit in units) != Counter(overview["units"]):
        return None
    return {
        "status": overview["status"],
        "result": overview.get("result"),
        "accepted": overview.get("accepted"),
        "units": units,
    }


def previous(path: Path, run_id: str, view: str) -> Row | None:
    """Recover the last complete observation for this run and profile location."""
    if not path.exists():
        return None
    latest = None
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            if (
                not line.endswith("\n")
                or row["run_id"] != run_id
                or row["view"] != view
                or row["source"] != "status_poll"
            ):
                raise ObservationError("Partial or unrelated log. Use a new private log.")
            latest = row["observation"]
            for unit in latest["units"]:
                unit_status(unit)
    return latest


def display(current: Row, prior: Row | None) -> None:
    """Report observed differences only, with attention for waits, holds and failures."""
    before = {unit["address"]: unit for unit in prior["units"]} if prior else {}
    for unit in current["units"]:
        old = before.get(unit["address"])
        if old == unit:
            continue
        alert = (
            unit["held"]
            or unit["status"] in {"waiting", "paused", "failed", "rejected"}
            or unit["wait_reason"] == "person"
        )
        label = "ATTENTION" if alert else "observed"
        status = unit["status"]
        if old and old["status"] != status:
            status = f"{old['status']} -> {status}"
        reason = f" {unit['wait_reason']}" if unit["wait_reason"] else ""
        held = " held" if unit["held"] else ""
        print(
            f"{label} {unit['address']} attempt {unit['attempt']} {status}{reason}{held}",
            flush=True,
        )
    status = current["status"]
    label = "ATTENTION" if status in {"pending", "paused", "ended"} else "observed"
    outcome = f" {current['result']} accepted={current['accepted']}" if status == "ended" else ""
    print(f"{label} run {status}{outcome}", flush=True)


def poll(profile_file: Path, run_id: str, log: Path, once: bool) -> None:
    """Poll using the profile selected by the operator. Never switch to another account."""
    profile = read_profile_file(profile_file)
    view = hashlib.sha256(f"{profile.server}\n{profile_file.resolve()}".encode()).hexdigest()
    prior = previous(log, run_id, view)
    first = True
    print(
        "Polling",
        run_id,
        "| current observations only | transitions can be missed",
        file=sys.stderr,
    )
    headers = {"Authorization": "Bearer " + profile.token}
    with httpx.Client(
        base_url=profile.server, headers=headers, trust_env=False, timeout=15
    ) as client:
        while True:
            current = observe(client, run_id)
            if current is None:
                if once:
                    raise ObservationError(
                        "Unit counts changed during the read. Repeat the observation."
                    )
                print("Counts changed during this poll. No observation saved.", file=sys.stderr)
            else:
                if current != prior:
                    record = {
                        "source": "status_poll",
                        "run_id": run_id,
                        "view": view,
                        "observed_at": datetime.now(UTC).isoformat(),
                        "observation": current,
                    }
                    with log.open("a", encoding="utf-8") as stream:
                        stream.write(json.dumps(record) + "\n")
                        stream.flush()
                        os.fsync(stream.fileno())
                if current != prior or first:
                    display(current, None if first and current == prior else prior)
                    first = False
                if once or current["status"] == "ended":
                    return
                prior = current
            time.sleep(POLL_SECONDS)


def main() -> None:
    """Run an explicit polling session with one private log per run and profile."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=UUID)
    parser.add_argument("--profile-file", type=Path, required=True)
    parser.add_argument("--log", type=Path, required=True)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    try:
        poll(args.profile_file, str(args.run), args.log, args.once)
    except KeyboardInterrupt:
        return
    except ObservationError as error:
        raise SystemExit(str(error)) from None
    except (ProfileRefused, OSError, KeyError, ValueError, TypeError, httpx.HTTPError):
        raise SystemExit(
            "Profile, service, response or log unavailable. Check access and resume."
        ) from None


if __name__ == "__main__":
    main()
