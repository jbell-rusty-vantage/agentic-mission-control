"""Opt-in production ingress worker assembly; no provider/network work on import."""

from __future__ import annotations

import asyncio
import os
from contextlib import AsyncExitStack, suppress
from typing import Any

import asyncpg
import httpx

from mission_control.adapters.postgres.ingress_drainer import listen_ingress
from mission_control.adapters.supabase_storage.ingress import (
    SupabaseArtifactPayloadStore,
    SupabaseQuarantineStore,
)
from mission_control.application.signals.artifacts import ArtifactCustodyService
from mission_control.bootstrap.api import application_pool
from mission_control.bootstrap.ingress_drainer import compose_ingress_drainer


async def start_worker_ingress(
    stack: AsyncExitStack,
    *,
    prepared: Any,
    settings: Any,
    client: Any,
) -> tuple[asyncio.Task[Any], ...]:
    if not getattr(settings, "ingress_drainer_enabled", False):
        return ()
    authentication = prepared.application.authentication
    binding = authentication.binding
    claim_pool = await application_pool(binding.database_secret_ref)
    stack.push_async_callback(claim_pool.close)
    scopes = [
        f"mc/{binding.installation_id}/{binding.application_id}/{tenant}"
        for tenant in sorted({t for g in authentication.grants for t in g.tenant_ids}, key=str)
    ]
    custody = None
    quarantine_bucket = getattr(settings, "ingress_quarantine_bucket", None)
    custody_bucket = getattr(settings, "ingress_custody_bucket", None)
    credential = getattr(settings, "ingress_storage_credential", None)
    if any((quarantine_bucket, custody_bucket, credential)):
        if (
            not all((quarantine_bucket, custody_bucket, credential, settings.db.url))
            or quarantine_bucket == custody_bucket
        ):
            raise RuntimeError(
                "ingress custody needs separate buckets and an application storage credential"
            )
        assert quarantine_bucket is not None and custody_bucket is not None
        assert credential is not None
        project_url = settings.db.url
        assert project_url is not None
        http = await stack.enter_async_context(httpx.AsyncClient(timeout=30))
        quarantine = SupabaseQuarantineStore(
            http,
            project_url=project_url,
            bucket=quarantine_bucket,
            credential=credential.get_secret_value(),
        )
        payloads = SupabaseArtifactPayloadStore(
            SupabaseQuarantineStore(
                http,
                project_url=project_url,
                bucket=custody_bucket,
                credential=credential.get_secret_value(),
            ),
            namespace=f"{binding.application_id}/{binding.installation_id}",
        )

        def custody(authority: Any) -> ArtifactCustodyService:
            return ArtifactCustodyService(quarantine, payloads, authority)

    notified = asyncio.Event()
    listen_ref = getattr(settings, "ingress_listen_secret_ref", None)
    if listen_ref:
        dsn = os.environ.get(listen_ref)
        if not dsn:
            raise RuntimeError("configured ingress LISTEN credential is unavailable")
        connection = await asyncpg.connect(dsn, statement_cache_size=0)
        stack.push_async_callback(connection.close)
        notified = await stack.enter_async_context(listen_ingress(connection))
    stop = asyncio.Event()
    tasks = tuple(
        asyncio.create_task(
            compose_ingress_drainer(
                claim_pool=claim_pool,
                runtime_pool=prepared.runtime_pool,
                request_scope=scope,
                request_scopes=tuple(scopes),
                temporal_client=client,
                artifact_custody=custody,
            ).run(stop, notified),
            name=f"ingress-drainer:{scope}",
        )
        for scope in scopes
    )

    async def shutdown() -> None:
        stop.set()
        notified.set()
        try:
            await asyncio.wait_for(
                asyncio.gather(*tasks), timeout=max(settings.worker_graceful_shutdown_seconds, 1)
            )
        finally:
            for task in tasks:
                task.cancel()
            with suppress(asyncio.CancelledError):
                await asyncio.gather(*tasks, return_exceptions=True)

    stack.push_async_callback(shutdown)
    return tasks
