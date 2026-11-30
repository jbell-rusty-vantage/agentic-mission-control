"""`show_status`, 01's one operation (7.3 and 12.2; R-01-50), owned by the Operation dispatcher.

It reports this Mission Control's release, the oldest client it serves, the registry's hash, the
database's contract version, which stores and services it can reach, and whether it is marked for
production. It never fails because a store it reads is down: a probe that raises or does not answer
within 2 seconds counts as false, and the contract version is then null. It reads nothing of a
tenant. The probes and the contract version are the API's entry point's to build (7.8), behind the
two faults of `application/ports/faults.py`.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass

from mission_control.application.edge.edge_codes import EDGE_OWNER
from mission_control.application.ports.faults import ServiceUnavailable, StoreUnavailable
from mission_control.domain.surface.edge_types import (
    CallContext,
    Handler,
    Hash,
    OperationEntry,
    RegistrySnapshot,
)

# Each probe, and the contract version, must answer within this many seconds: a starting value,
# replaced by the slowest healthy answer seen on the first deployment. The one statement of it:
# the probes of the processes and the object storage check read it from here.
PROBE_SECONDS = 2.0


@dataclass(frozen=True)
class ShowStatusRequest:
    pass


@dataclass(frozen=True)
class ShowStatusReply:
    release: str  # this server's release (`RELEASE`)
    oldest_client: str  # the oldest release whose snapshot the server ships
    registry_hash: Hash
    contract_version: str | None  # `contract_version()`; None on StoreUnavailable or past 2 seconds
    reachable: Mapping[str, bool]  # one key for each registered probe
    production: bool  # `MC_PRODUCTION` (SD-164)


Probe = Callable[[], Awaitable[bool]]  # true when the store or service answered within 2 seconds


@dataclass(frozen=True)
class StatusSources:
    snapshot: RegistrySnapshot
    oldest_client: str
    production: bool
    contract_version: Callable[[], Awaitable[str | None]]
    probes: Mapping[str, Probe]


async def _probe(probe: Probe) -> bool:
    try:
        return bool(await asyncio.wait_for(probe(), PROBE_SECONDS))
    except Exception:  # a probe that raises or times out counts as false (7.3)
        return False


async def _contract_version(sources: StatusSources) -> str | None:
    try:
        return await asyncio.wait_for(sources.contract_version(), PROBE_SECONDS)
    except (StoreUnavailable, ServiceUnavailable, TimeoutError):
        return None


def make_show_status(sources: Callable[[], StatusSources]) -> Handler:
    """The handler of `show_status`, over the sources the API's entry point builds.

    `sources` gives them at each call: they hold the registry's snapshot, which `snapshot` makes
    after this handler's entry is registered, so the entry point gives them once it has it."""

    async def show_status(call: CallContext, request: ShowStatusRequest) -> ShowStatusReply:
        given = sources()
        names = sorted(given.probes)
        answers = await asyncio.gather(*(_probe(given.probes[name]) for name in names))
        return ShowStatusReply(
            release=given.snapshot.release,
            oldest_client=given.oldest_client,
            registry_hash=given.snapshot.registry_hash,
            contract_version=await _contract_version(given),
            reachable=dict(zip(names, answers, strict=True)),
            production=given.production,
        )

    return show_status


SHOW_STATUS_SUMMARY = (
    "Report this Mission Control's release, the oldest client it serves, and which stores it can "
    "reach."
)


def show_status_entry(handler: Handler) -> OperationEntry:
    """`SHOW_STATUS` of 7.3, with the handler `make_show_status` built."""
    return OperationEntry(
        name="show_status",
        mode="read",
        principals=frozenset({"person", "agent"}),
        person_only=False,
        features=("mc.observe-explain",),
        owner=EDGE_OWNER,
        request=ShowStatusRequest,
        reply=ShowStatusReply,
        summary=SHOW_STATUS_SUMMARY,
        group="find_and_author",
        surfaces=frozenset({"api", "mcp", "cli"}),
        document_field=None,
        handler=handler,
    )
