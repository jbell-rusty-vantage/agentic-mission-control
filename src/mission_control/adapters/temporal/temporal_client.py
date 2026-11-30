"""The Temporal client of the API, scheduler and work processes (01, 7.8; R-01-3, R-01-10).

The API process is a Temporal client only: it starts a workflow and sends a Signal, and runs no
workflow code. At build step 1 nothing starts a workflow, so the API uses this module for the probe
`temporal` of `show_status` alone, and the scheduler and work processes connect and wait for
Temporal when it is absent (A8: Temporal is not a start-up check).

The address and the namespace are `MC_TEMPORAL_ADDRESS` and `MC_TEMPORAL_NAMESPACE`.
"""

from __future__ import annotations

import asyncio
import logging

from temporalio.client import Client
from temporalio.service import PayloadLimitsConfig

from mission_control.application.ports.faults import ServiceUnavailable

# Mission Control keeps payloads small (ids and hashes, never bodies, R-01-14): warn well below
# the server's 2 MiB blob limit, and at the server's own memo warning size.
PAYLOADS_WARN_SIZE = 512 * 1024
MEMO_WARN_SIZE = 2 * 1024
# A probe answers within 2 seconds or counts as false (01, 7.3; a starting value).
PROBE_SECONDS = 2.0
# How often a worker process tries again while Temporal is absent (a starting value).
RECONNECT_SECONDS = 2.0

log = logging.getLogger(__name__)


class TemporalClient:
    """One connection to Temporal, opened on its first use."""

    def __init__(self, address: str, namespace: str) -> None:
        self.address = address
        self.namespace = namespace
        self._client: Client | None = None
        self._lock = asyncio.Lock()

    async def connect(self) -> Client:
        """The connected client; Temporal that does not answer: `ServiceUnavailable("temporal")`."""
        async with self._lock:
            if self._client is None:
                try:
                    self._client = await Client.connect(
                        self.address,
                        namespace=self.namespace,
                        payload_limits=PayloadLimitsConfig(
                            payloads_warn_size=PAYLOADS_WARN_SIZE, memo_warn_size=MEMO_WARN_SIZE
                        ),
                    )
                except Exception as error:  # any failure to connect: Temporal did not answer
                    raise ServiceUnavailable("temporal") from error
            return self._client

    async def reachable(self) -> bool:
        """True when Temporal answered its health call within 2 seconds; it never raises."""
        try:
            async with asyncio.timeout(PROBE_SECONDS):
                client = await self.connect()
                return bool(await client.service_client.check_health())
        except Exception:  # a probe that raises or times out counts as false (01, 7.3)
            return False

    async def wait_connected(self) -> Client:
        """Connect, trying again every RECONNECT_SECONDS while Temporal is absent."""
        while True:
            try:
                return await self.connect()
            except ServiceUnavailable:
                log.info("temporal_waiting address=%s namespace=%s", self.address, self.namespace)
                await asyncio.sleep(RECONNECT_SECONDS)
