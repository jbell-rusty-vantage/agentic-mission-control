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

from mission_control.application.ports.faults import ServiceUnavailable, StoreUnavailable
from mission_control.domain.surface.edge_types import (
    CallContext,
    Hash,
    RegistrySnapshot,
)

# Each probe, and the contract version, must answer within this many seconds: a starting value,
# replaced by the slowest healthy answer seen on the first deployment. The one statement of it:
# the probes of the processes and the object storage check read it from here.
PROBE_SECONDS = 2.0


@dataclass(frozen=True)
class ShowStatusRequest:
    """Read the status of the installation without filters."""


@dataclass(frozen=True)
class ShowStatusReply:
    """Release, contract version and service reachability for this installation."""

    release: str  # this server's release (`RELEASE`)
    oldest_client: str  # the oldest release whose snapshot the server ships
    registry_hash: Hash
    contract_version: str | None  # `contract_version()`; None on StoreUnavailable or past 2 seconds
    reachable: Mapping[str, bool]  # one key for each registered probe
    production: bool  # `MC_PRODUCTION` (SD-164)


Probe = Callable[[], Awaitable[bool]]  # true when the store or service answered within 2 seconds


@dataclass(frozen=True)
class StatusSources:
    """Published registry and the probes provided at API startup."""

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


class InstallationStatus:
    """Report release, contract and service health to SystemHandlers.

    The API supplies a callable because the status sources include the registry hash,
    which exists only after the operations have been registered.
    """

    def __init__(self, sources: Callable[[], StatusSources]) -> None:
        self.sources = sources

    async def show(self, call: CallContext, request: ShowStatusRequest) -> ShowStatusReply:
        """Read the published registry and probe the installation's services."""
        given = self.sources()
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
