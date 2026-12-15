"""Replay and follow one run using only the versioned status reader.

Run with an explicit missionctl profile file and a private JSONL log. Each
line commits one page and its cursor before the watcher acknowledges it.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
import socketio

from mission_control.adapters.local.missionctl_profile import (
    MissionctlProfile,
    ProfileRefused,
    read_profile_file,
)
from mission_control.domain.engine.canonical_json import hash_canonical
from mission_control.domain.record.run_events import PROJECTION, PROTOCOL, SUBMITTER_KINDS

# Both the HTTP cut and the live stream must select exactly the same audience.
SELECTION = {
    "protocol": PROTOCOL,
    "projection": PROJECTION,
    "detail": "status",
    "kinds": sorted(SUBMITTER_KINDS),
    "heads": ["outline"],
}
ATTENTION = {
    "launch.waiting",
    "stage.waiting",
    "stage.paused",
    "stage.failed",
    "stage.rejected",
    "request.opened",
    "budget.waiting",
    "approval.revoked",
    "takeover.held",
}
# Bound reconnect attempts so an expired credential cannot poll indefinitely.
RETRY_LIMIT = 4
# Only the decoded wire envelope and JSONL pages are untyped.
Page = dict[str, Any]


class WatchError(Exception):
    """Stop delivery without advancing a cursor across a refusal or gap."""


def check_item(item: Page, sequence: int) -> None:
    """Check continuity, the closed metadata shape and the canonical digest."""
    payload = item["payload"]
    if (
        set(item) != {"seq", "id", "at", "kind", "payload", "digest"}
        or type(item["seq"]) is not int
        or item["seq"] != sequence
        or item["kind"] not in SUBMITTER_KINDS
        or not re.fullmatch("[a-f0-9]{64}", item["id"])
        or not re.fullmatch("[0-9TZ.:+-]+", item["at"])
        or set(payload) - {"address", "attempt", "generation", "exchange"}
        or not isinstance(payload["address"], str)
        or (payload["address"] and not payload["address"].isprintable())
        or type(payload["attempt"]) is not int
        or any(type(payload[key]) is not int for key in payload if key != "address")
        or item["digest"] != hash_canonical({k: item[k] for k in ("id", "at", "kind", "payload")})
    ):
        raise WatchError("Gap, unexpected field or changed event digest.")


@dataclass
class RunLog:
    """Recover a single reader's last committed page and reject ambiguous replay."""

    run_id: str
    path: Path | None
    scope: str = ""
    cursor: str = ""
    sequence: int = 0
    seen: set[str] = field(default_factory=set)
    ended: bool = False
    collect: Callable[[Page], None] | None = None

    def restore(self) -> None:
        """Validate the private log without replaying cached notifications."""
        if self.path is not None and self.path.exists():
            with self.path.open(encoding="utf-8") as stream:
                for line in stream:
                    if not line.endswith("\n"):
                        raise WatchError(
                            "Partial log line. Preserve this file and replay to a new log."
                        )
                    self.accept(json.loads(line), "cache")

    def request(self) -> Page:
        """Resume the exact projection, or request its full retained history."""
        start = {"start": "resume", "cursor": self.cursor} if self.cursor else {"start": "history"}
        return {**SELECTION, **start, "run_id": self.run_id}

    def accept(self, page: Page, source: str) -> None:
        """Commit a validated page before the caller can acknowledge it."""
        if page.get("state") != "changes":
            raise WatchError("Gap or unsupported subscription. Check scope and server version.")
        items = page["items"]
        if (
            page["run_id"] != self.run_id
            or page["detail"] != "status"
            or page["protocol"] != PROTOCOL
            or page["projection"] != PROJECTION
            or not re.fullmatch("[a-f0-9]{64}", page["scope"])
            or (self.scope and page["scope"] != self.scope)
            or type(page["more"]) is not bool
            or type(page["from"]) is not int
            or type(page["to"]) is not int
            or not isinstance(items, list)
            or page["from"] != self.sequence
            or page["to"] != self.sequence + len(items)
            or str(UUID(page["cursor"])) != page["cursor"]
            or (page["more"] and not items)
        ):
            raise WatchError(
                "Run, scope or sequence changed. Replay to a new log after authorization."
            )
        new_ids: set[str] = set()
        for number, item in enumerate(items, self.sequence + 1):
            check_item(item, number)
            if item["id"] in self.seen or item["id"] in new_ids:
                raise WatchError("Duplicate event identity.")
            new_ids.add(item["id"])
        if self.collect is None and source != "cache" and (items or not self.cursor):
            if self.path is None:
                raise WatchError("A writer needs a private log.")
            keys = (
                "state",
                "run_id",
                "protocol",
                "projection",
                "detail",
                "scope",
                "cursor",
                "from",
                "to",
                "more",
                "items",
            )
            with self.path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps({key: page[key] for key in keys}) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
        self.scope, self.cursor, self.sequence = page["scope"], page["cursor"], page["to"]
        self.seen.update(new_ids)
        for item in items:
            self.ended |= item["kind"] == "run.ended"
            if self.collect is not None:
                self.collect(item)
            elif source != "cache":
                notify(item, source)


def notify(item: Page, source: str) -> None:
    """Distinguish historical waits from new events requiring attention."""
    payload = item["payload"]
    alert = item["kind"] in ATTENTION
    bell = "\a" if alert and source == "live" and sys.stdout.isatty() else ""
    print(
        bell + source,
        item["seq"],
        item["at"],
        payload["address"] or "-",
        payload["attempt"],
        item["kind"],
        "ATTENTION" if alert else "",
        flush=True,
    )


async def replay(profile: MissionctlProfile, log: RunLog, *, max_pages: int | None = None) -> None:
    """Catch up over HTTP through the first page's fixed high-water mark."""
    headers = {"Authorization": "Bearer " + profile.token}
    async with httpx.AsyncClient(
        base_url=profile.server, headers=headers, trust_env=False
    ) as client:
        through = None
        pages = 0
        while True:
            if max_pages is not None and pages >= max_pages:
                raise WatchError("History incomplete at page limit. No interval verified.")
            pages += 1
            request = log.request()
            if through:
                request["through"] = through
            response = await client.post(
                "/v1/reads/run_subscription", json=request, headers={"MC-Request-Id": uuid4().hex}
            )
            if response.status_code != 200:
                raise WatchError(
                    f"HTTP {response.status_code}. Check profile, grant and API version."
                )
            page = response.json()["reply"]["receipt"]
            if through and page.get("state") == "changes" and page.get("cut_cursor") != through:
                raise WatchError("Replay cut changed.")
            log.accept(page, "replay")
            through = through or page["cut_cursor"]
            if not page["more"]:
                if log.cursor != through:
                    raise WatchError("Incomplete HTTP replay.")
                return


async def follow(profile: MissionctlProfile, log: RunLog) -> None:
    """Receive one socket generation, ending on a control message or disconnect."""
    if log.collect is not None or log.path is None:
        raise WatchError("Live delivery requires a writable log.")
    client = socketio.AsyncClient(reconnection=False, handle_sigint=False)
    loop = asyncio.get_running_loop()
    ready: asyncio.Future[Page] = loop.create_future()
    done: asyncio.Future[None] = loop.create_future()
    delivery = 0

    def stop(*args: object) -> None:
        if not done.done():
            done.set_exception(
                WatchError("Stream interrupted by server. Recheck scope and resume.")
            )

    @client.event
    def disconnect(*args: object) -> None:
        if not done.done():
            done.set_exception(ConnectionError())

    @client.event
    async def changes(page: Page) -> Page | None:
        nonlocal delivery
        binding = await ready
        if done.done():
            return None
        try:
            delivery += 1
            if (
                page["delivery"] != delivery
                or page["subscription"] != binding["subscription"]
                or page["generation"] != binding["generation"]
            ):
                raise WatchError("Wrong delivery or subscription.")
            log.accept(page, "live")
            if log.ended:
                done.set_result(None)
            return {key: page[key] for key in ("subscription", "generation", "delivery", "cursor")}
        except (WatchError, OSError, ValueError, KeyError, TypeError) as error:
            done.set_exception(error)
            return None

    for event in ("gap", "behind", "resync", "snapshot"):
        client.on(event, stop)
    try:
        await client.connect(
            profile.server,
            transports=["websocket"],
            auth={"token": profile.token, "request_id": uuid4().hex},
            wait_timeout=8,
        )
        binding = await client.call("subscribe", log.request(), timeout=10)
        if (
            binding["state"] != "subscribed"
            or binding["protocol"] != PROTOCOL
            or binding["projection"] != PROJECTION
        ):
            raise WatchError("Subscription unavailable.")
        ready.set_result(binding)
        await done
    finally:
        ready.cancel()
        done.cancel()
        if client.connected:
            await client.disconnect()


async def watch(profile_file: Path, log: RunLog, once: bool) -> None:
    """Read a newly issued profile on reconnect without switching readers."""
    log.restore()
    for failure in range(RETRY_LIMIT + 1):
        try:
            profile = read_profile_file(profile_file)
            await replay(profile, log)
            print("Caught up", log.run_id, "through", log.sequence, file=sys.stderr)
            if once or log.ended:
                return
            await follow(profile, log)
            return
        except (
            httpx.TransportError,
            socketio.exceptions.SocketIOError,
            ConnectionError,
            TimeoutError,
        ):
            if failure == RETRY_LIMIT:
                raise WatchError(
                    "Disconnected. Check service and renew the same profile."
                ) from None
            print("Transport lost. Resuming from the committed cursor.", file=sys.stderr)
            await asyncio.sleep(2)


def main() -> None:
    """Read a private profile and watch until interrupted or caught up with --once."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=UUID)
    parser.add_argument("--profile-file", required=True, type=Path)
    parser.add_argument("--log", required=True, type=Path)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    try:
        asyncio.run(watch(args.profile_file, RunLog(str(args.run), args.log), args.once))
    except KeyboardInterrupt:
        return
    except WatchError as error:
        raise SystemExit(str(error)) from None
    except (OSError, ValueError, TypeError, KeyError, ProfileRefused):
        raise SystemExit(
            "Invalid profile, status page or log. Check permissions and format."
        ) from None


if __name__ == "__main__":
    main()
