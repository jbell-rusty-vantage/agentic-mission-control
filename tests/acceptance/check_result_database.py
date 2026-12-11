"""The database half of 03 AC-14 on the local installation's API login."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4, uuid5

import asyncpg
import pytest
import yaml
from tests.acceptance.test_01_architecture import read_env

from mission_control.adapters.postgres.scope import AsyncpgLoginPool, Scope
from mission_control.adapters.postgres.wrappers import functions, reads
from mission_control.bootstrap.process_settings import read_settings
from mission_control.bootstrap.serving import build_object_storage
from mission_control.domain.engine.canonical_json import hash_bytes, hash_canonical
from mission_control.domain.surface.edge_types import TenantId


class _WalkPool:
    """The generated wrappers use savepoints inside a single transaction rolled back by the walk."""

    login = "mc_api"

    def __init__(self, connection: asyncpg.Connection) -> None:
        self.connection = connection

    @asynccontextmanager
    async def acquire(self) -> AsyncIterator[asyncpg.Connection]:
        yield self.connection


def check_result_database_walk() -> None:
    asyncio.run(_walk())


def check_refusal_recorded(reply: dict[str, Any]) -> None:
    """Compare the authenticated check's stored provenance and full detail to the API reply."""
    asyncio.run(_read_refusal(reply))


async def _read_refusal(reply: dict[str, Any]) -> None:
    env = read_env()
    settings = read_settings("api", env)
    installation = yaml.safe_load(settings.path("MC_INSTALLATION_FILE").read_text(encoding="utf-8"))
    tenant = installation["tenant"]
    scope = Scope(TenantId(UUID(tenant["id"])), tenant["application"])
    pool = AsyncpgLoginPool("mc_api", settings.login_url("mc_api"))
    custody, _, close = build_object_storage("api", settings, pool)
    try:
        rows = await reads.check_result_by_manifest(
            pool, scope, scope.tenant, reply["manifest_hash"], 1000
        )
        (result,) = [row for row in rows if str(row.id) == reply["check_result"]]
        owner = installation["owner"]["principal"]
        assert result.subject_id == UUID(owner)
        assert result.actor_chain == [{"principal": owner, "kind": "person"}]
        assert result.authority == {"grant": "owner"}
        (refusal,) = result.refusals
        assert refusal["detail_ref"] == reply["refusals"][0]["detail_ref"]
        digest = refusal["detail_ref"]
        (blob,) = await reads.blob_state(pool, scope, digest)
        detail = await custody.get(scope.tenant, digest)
        assert blob.state == "present" and blob.size == len(detail)
        assert hash_bytes(detail) == digest
        assert json.loads(detail) == {
            key: value for key, value in refusal.items() if key != "detail_ref"
        }
    finally:
        await close()
        await pool.close()


async def _walk() -> None:
    env = read_env()
    installed = yaml.safe_load(
        await asyncio.to_thread(Path(env["MC_INSTALLATION_FILE"]).read_text, encoding="utf-8")
    )["tenant"]
    first = TenantId(UUID(installed["id"]))
    application = installed["application"]
    installer = AsyncpgLoginPool(
        "mc_installation", env["MC_DATABASE_URL_ADMIN"], role="mc_installation"
    )
    try:
        peer = await functions.create_tenant(
            installer, uuid5(first, "03-ac-14"), application, "walk-03-ac-14"
        )
    finally:
        await installer.close()
    scopes = (Scope(first, application), Scope(peer, application))
    pool = AsyncpgLoginPool("mc_api", env["MC_DATABASE_URL_API"])
    try:
        async with pool.acquire() as connection:
            tx = connection.transaction()
            await tx.start()
            try:
                await _check_with_two_tenants(_WalkPool(connection), scopes)
            finally:
                await tx.rollback()
    finally:
        await pool.close()


async def _check_with_two_tenants(pool: _WalkPool, scopes: tuple[Scope, Scope]) -> None:
    workflow_id, subject_id = uuid4(), uuid4()
    manifest_hash = hash_canonical("AC-14 manifest")
    lock_hash = hash_canonical({})
    args: dict[str, Any] = {
        "p_workflow_id": workflow_id,
        "p_manifest_hash": manifest_hash,
        "p_result_hash": hash_canonical("AC-14 result"),
        "p_release": "dev",
        "p_catalog_generation": "fixture",
        "p_provider_table_version": "fixture",
        "p_outcome": "passed",
        "p_refusals": [],
        "p_open_items": [],
        "p_warnings": [],
        "p_forecast_hash": None,
        "p_lock_hash": lock_hash,
        "p_lock_entries": {},
        "p_subject_id": subject_id,
        "p_actor_chain": [{"principal": str(subject_id), "kind": "person"}],
        "p_authority": {"basis": "owner"},
    }
    for scope in scopes:
        await functions.record_check(pool, scope, p_tenant_id=scope.tenant, **args)

    for scope, other in (scopes, scopes[::-1]):
        for tenant, count in ((scope.tenant, 1), (other.tenant, 0)):
            assert (
                len(await reads.check_result_by_manifest(pool, scope, tenant, manifest_hash, 2))
                == count
            )
            assert (
                len(
                    await reads.check_result_by_lock(
                        pool, scope, tenant, lock_hash, workflow_id, manifest_hash, None
                    )
                )
                == count
            )
            assert len(await reads.lock_by_hash(pool, scope, tenant, lock_hash)) == count

    scope = scopes[0]
    for table in ("check_result", "lock"):
        async with pool.connection.transaction():
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                async with pool.connection.transaction():
                    await pool.connection.execute(
                        f"INSERT INTO mission_control.{table} SELECT * FROM mission_control.{table}"
                    )
    assert await functions.record_check(pool, scope, p_tenant_id=scope.tenant, **args)
    for missing in ("p_catalog_generation", "p_subject_id", "p_actor_chain", "p_authority"):
        invalid_hash = hash_canonical(missing)
        invalid = {**args, missing: None, "p_manifest_hash": invalid_hash}
        with pytest.raises(asyncpg.PostgresError) as refused:
            await functions.record_check(pool, scope, p_tenant_id=scope.tenant, **invalid)
        assert refused.value.sqlstate == "MC301"
        assert not await reads.check_result_by_manifest(pool, scope, scope.tenant, invalid_hash, 2)
