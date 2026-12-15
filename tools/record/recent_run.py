"""Inspect a UTC interval of authorized status events without mutating a watcher's log."""

from __future__ import annotations

import argparse
import asyncio
import json
from collections import deque
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import httpx
from tools.record.poll_status import ObservationError, observe
from tools.record.watch_run import Page, RunLog, WatchError, replay

from mission_control.adapters.local.missionctl_profile import (
    MissionctlProfile,
    ProfileRefused,
    read_profile_file,
)
from mission_control.domain.record.run_events import SUBMITTER_KINDS

# At most 100 new pages of 50 transitions each. Cached events are streamed from disk.
MAX_PAGES = 100


def timestamp(raw: str) -> datetime:
    """Require an explicit offset, including for absolute command line times."""
    value = datetime.fromisoformat(raw)
    if value.tzinfo is None:
        raise ValueError("An offset or Z is required.")
    return value.astimezone(UTC)


async def inspect_window(
    profile: MissionctlProfile,
    run: str,
    start: datetime,
    end: datetime,
    *,
    cache: Path | None = None,
    stage: str = "",
    kinds: tuple[str, ...] = (),
    limit: int = 25,
) -> Page:
    """Verify the whole prefix before releasing even one cached observation."""
    if not 1 <= limit <= 100 or start >= end or not SUBMITTER_KINDS.issuperset(kinds):
        raise ValueError("Invalid interval or filter.")
    selected: deque[Page] = deque(maxlen=limit)
    matches = 0

    def collect(item: Page) -> None:
        nonlocal matches
        address = item["payload"]["address"]
        if stage and address != stage and not address.startswith(stage + "/"):
            return
        if kinds and item["kind"] not in kinds:
            return
        if start <= timestamp(item["at"]) < end:
            matches += 1
            selected.append({key: item[key] for key in ("seq", "at", "kind", "payload", "id")})

    log = RunLog(run, cache, collect=collect)
    if cache is not None:
        log.restore()
    cached = log.sequence
    # Even a complete or ended cache needs a successful resume under current authority.
    await replay(profile, log, max_pages=MAX_PAGES)
    current = None
    try:
        with httpx.Client(
            base_url=profile.server,
            headers={"Authorization": "Bearer " + profile.token},
            trust_env=False,
        ) as client:
            current = observe(client, run)
    except (ObservationError, httpx.HTTPError):
        # The subscription conveys no right to read unit state.
        pass
    return {
        "run_id": run,
        "from_inclusive": start.isoformat(),
        "until_exclusive": end.isoformat(),
        "stage": stage,
        "kinds": list(kinds),
        "through_seq": log.sequence,
        "cached_through_seq": cached,
        "matches": matches,
        "omitted": matches - len(selected),
        "events": list(selected),
        "current_separate_read": current,
        "current_state": "observed" if current is not None else "unavailable or changing",
    }


def main() -> None:
    """Print a bounded report only after authenticated replay to a fixed cut."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=UUID)
    parser.add_argument("--profile-file", required=True, type=Path)
    parser.add_argument("--cache", type=Path, help="Optional read-only watcher JSONL")
    interval = parser.add_mutually_exclusive_group()
    interval.add_argument("--seconds", type=int, default=120)
    interval.add_argument("--since", type=timestamp)
    parser.add_argument("--until", type=timestamp)
    parser.add_argument("--stage", default="")
    parser.add_argument("--kind", action="append", choices=sorted(SUBMITTER_KINDS))
    parser.add_argument("--limit", type=int, default=25)
    args = parser.parse_args()
    try:
        now = datetime.now(UTC)
        end = args.until or now
        start = args.since or end - timedelta(seconds=args.seconds)
        if end > now or start >= end or not 1 <= args.limit <= 100:
            parser.error("Use a past interval and a limit from 1 to 100.")
        report = asyncio.run(
            inspect_window(
                read_profile_file(args.profile_file),
                str(args.run),
                start,
                end,
                cache=args.cache,
                stage=args.stage,
                kinds=tuple(args.kind or ()),
                limit=args.limit,
            )
        )
    except WatchError as error:
        raise SystemExit(str(error)) from None
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        OverflowError,
        httpx.HTTPError,
        ProfileRefused,
    ):
        raise SystemExit("No verified interval. Check access, service, dates and cache.") from None
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
