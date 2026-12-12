"""03 §18.3: a refused F0 needs a new detail blob, but the object store is unavailable."""

from __future__ import annotations

import asyncio
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import yaml
from tests.acceptance.test_01_architecture import ROOT, bearer, owner_token, read_env, stack_module

from mission_control.adapters.postgres.scope import AsyncpgLoginPool, Scope
from mission_control.adapters.postgres.wrappers import reads
from mission_control.domain.engine.canonical_json import hash_bytes
from mission_control.domain.surface.edge_types import TenantId


def stopped_store_walk() -> dict[str, object]:
    env, stack = read_env(), stack_module()
    tenant = yaml.safe_load(Path(env["MC_INSTALLATION_FILE"]).read_text(encoding="utf-8"))["tenant"]
    scope = Scope(TenantId(UUID(tenant["id"])), tenant["application"])
    document = yaml.safe_load(
        (ROOT / "tests/tables/compiler/fixtures/manifests/f0.yaml").read_bytes()
    )
    # An output schema the catalog does not hold (NAME_NOT_FOUND): offline validation resolves no
    # ref and passes it, so workflow_compose runs the catalog check, whose refusal needs a detail
    # blob. (A binding to no output, which this walk used before U16, is now refused offline and
    # needs no store.)
    document["workflow"]["stages"][0]["outputs"][0]["schema"] = "schema:sdk-list@9"
    # The refusal fingerprint includes the raw document hash. A fresh YAML comment makes the
    # detail new even when an earlier walk already stored an otherwise identical refusal.
    manifest = yaml.safe_dump(document).encode() + f"\n# {uuid4()}\n".encode()
    digest = hash_bytes(manifest)

    async def row_count() -> int:
        pool = AsyncpgLoginPool("mc_api", env["MC_DATABASE_URL_API"])
        try:
            return len(await reads.check_result_by_manifest(pool, scope, scope.tenant, digest, 2))
        finally:
            await pool.close()

    stack.refuse_another_claim()
    before = asyncio.run(row_count())
    assert before == 0
    stack.compose("stop", "object-storage")
    try:
        response = httpx.post(
            env["MC_API_URL"] + "/v1/acts/workflow_compose",
            headers=bearer(owner_token(env)),
            files={
                "request": (None, b"{}", "application/json"),
                "manifest": ("f0.yaml", manifest, "application/octet-stream"),
            },
            timeout=150,
        )
        assert response.status_code == 503, response.text
        (refusal,) = response.json()["refusals"]
        assert (refusal["code"], refusal["reason"], refusal["kind"]) == (
            "STORE_UNAVAILABLE",
            "object_storage",
            "passing",
        )
        assert refusal["retry_safe"] is True
        after = asyncio.run(row_count())
        assert after == 0
        return {
            "manifest_hash": digest,
            "http_status": response.status_code,
            "refusal": refusal,
            "check_results_before": before,
            "check_results_after": after,
        }
    finally:
        stack.compose("start", "object-storage")
        stack.wait_for("object-storage", lambda: stack.head_bucket(env))
